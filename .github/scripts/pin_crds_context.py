"""Generate a release-only manifest with a concrete Roman CRDS context."""

import os
from pathlib import Path
import re
import sys

import yaml


def edit_context(server):
    # CRDS reads configuration during import. Run in a dedicated CI process.
    os.environ["CRDS_SERVER_URL"] = server
    os.environ["CRDS_OBSERVATORY"] = "roman"
    from crds.client import api

    return api.get_server_info()["edit_context"]


def pin(manifest, output, lookup=edit_context):
    document = yaml.safe_load(Path(manifest).read_text(encoding="utf-8"))
    settings = document["other_variables"]
    if settings["CRDS_OBSERVATORY"] != "roman":
        raise ValueError("Expected Roman CRDS settings")
    requested = settings["CRDS_CONTEXT"]
    resolved = lookup(settings["CRDS_SERVER_URL"]) if requested == "roman-edit" else requested
    if not isinstance(resolved, str) or not re.fullmatch(r"roman_[0-9]+\.pmap", resolved):
        raise ValueError(f"Expected a numbered Roman CRDS context, got {resolved!r}")
    settings["CRDS_CONTEXT"] = resolved
    Path(output).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    print(f"Release CRDS context: {requested} -> {resolved}")


if __name__ == "__main__":
    pin(*sys.argv[1:])
