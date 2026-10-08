"""Include the authenticated standalone basis of each native checkpoint; never follow chains."""
from __future__ import annotations
import hashlib

from .receipt_inventory import (
    Closure, SNAPSHOT_ARTIFACT_TAG, compute_checkpoint_fingerprints, digest,
    integer, normal_relative, read_json, require,
)

# Same bounded catalog as resident/command/packing.rs, not a new retention policy.
PACKED_CATALOG_BYTES = 1 << 20


def add_packed_catalog(closure: Closure, checkpoint_root: str) -> dict[str, dict]:
    """Preserve registered physical copies even while the preferred raw source still exists.

    The caller holds the original ledger lease and matches every returned original identity
    to an immutable ledger pointer. A publication receipt never grants removal authority.
    """
    directory = normal_relative(closure.config["checkpoint_directory"])
    owned = "/".join(p for p in (checkpoint_root, directory) if p) + "/"
    relative = owned + "packed_catalog.v1.json"
    try:
        (closure.root / relative).lstat()
    except FileNotFoundError:
        return {}
    maximum = min(PACKED_CATALOG_BYTES, closure.bounds.text)
    path = closure.add(relative, "b", maximum=maximum)
    catalog = read_json(path, maximum, closure.files[relative].sha256)
    require(set(catalog) == {"schema", "receipts"}
            and catalog["schema"] == "crypto.v3.checkpoint_packed_catalog.v1"
            and isinstance(catalog["receipts"], list)
            and len(catalog["receipts"]) <= closure.bounds.entries,
            "packed catalog schema/entry bound differs")
    originals, previous = {}, ""
    for row in catalog["receipts"]:
        require(isinstance(row, dict)
                and set(row) == {"original", "physical", "basis", "verified_at_ms"},
                "packed catalog receipt fields differ")
        integer(row["verified_at_ms"], "packed verification time")
        for key in ("original", "physical", "basis"):
            validate_catalog_pointer(row[key], directory, closure.config["max_checkpoint_file_bytes"])
        original, physical, basis = (row[key] for key in ("original", "physical", "basis"))
        require(original["path"] > previous and original != basis
                and physical["path"] == original["path"] + ".packed"
                and all(value["path"] == f"{directory}/{value['sha256']}.cpipc"
                        for value in (original, basis)),
                "packed catalog order/duplicate/identity differs")
        previous = original["path"]
        original_relative = "/".join(p for p in (checkpoint_root, previous) if p)
        add_packed_checkpoint(closure, checkpoint_root, original, original_relative, owned,
                              expected_physical=physical, expected_basis=basis)
        originals[previous] = original
    return originals


def validate_catalog_pointer(pointer: dict, directory: str, maximum: int) -> None:
    require(isinstance(pointer, dict) and set(pointer) == {"sha256", "bytes", "path"},
            "packed catalog pointer fields differ")
    digest(pointer["sha256"])
    require(0 < integer(pointer["bytes"], "packed catalog bytes") <= maximum
            and normal_relative(pointer["path"]).rsplit("/", 1)[0] == directory,
            "packed catalog pointer outside owner/byte bound")


def add_checkpoint(closure: Closure, checkpoint_root: str, pointer: dict, *, standalone=False) -> None:
    relative = "/".join(p for p in (checkpoint_root, normal_relative(pointer["path"])) if p)
    owned = "/".join(p for p in (checkpoint_root,
                     normal_relative(closure.config["checkpoint_directory"])) if p) + "/"
    require(relative.startswith(owned), "original CP pointer outside declared checkpoint owner")
    require(relative.rsplit("/", 1)[-1] == pointer["sha256"] + ".cpipc",
            "original checkpoint filename differs from digest")
    try:
        (closure.root / relative).lstat()
    except FileNotFoundError:
        add_packed_checkpoint(closure, checkpoint_root, pointer, relative, owned)
        return
    path = closure.add(relative, "b", expected=pointer,
                       maximum=closure.config["max_checkpoint_file_bytes"], artifact=True)
    with path.open("rb") as reader:
        magic = reader.read(8)
        if magic == b"CV3CP001":
            return
        require(not standalone, "native checkpoint basis must be standalone")
        require(magic == b"CV3CP002", "native checkpoint codec version differs")
        basis = read_basis(reader, closure)
    add_checkpoint(closure, checkpoint_root, basis, standalone=True)


def read_exact(reader, size):
    data = reader.read(size)
    require(len(data) == size, "truncated native checkpoint archive/header")
    return data


def read_basis(reader, closure):
    header = read_exact(reader, 44)
    size = int.from_bytes(header[40:44], "little")
    require(0 < size <= min(65536, closure.bounds.text), "native checkpoint basis path bound")
    path = normal_relative(read_exact(reader, size).decode("utf-8"))
    return {"sha256": header[:32].hex(), "bytes": integer(int.from_bytes(header[32:40], "little"),
            "native checkpoint basis bytes", 1), "path": path}


def add_packed_checkpoint(closure, checkpoint_root, pointer, relative, owned, *,
                          expected_physical=None, expected_basis=None):
    maximum = closure.config["max_checkpoint_file_bytes"]
    expected_bytes = integer(pointer["bytes"], "original checkpoint bytes", 1)
    require(expected_bytes <= maximum, "native checkpoint original byte limit")
    packed_path = closure.add(relative + ".packed", "b", maximum=maximum)
    if expected_physical is not None:
        plain, native, size = compute_checkpoint_fingerprints(packed_path, maximum)
        require((native, size) == (expected_physical["sha256"], expected_physical["bytes"])
                and plain == closure.files[relative + ".packed"].sha256,
                "packed catalog physical identity differs")
    hasher = hashlib.sha256(SNAPSHOT_ARTIFACT_TAG.encode() + b"\0")
    with packed_path.open("rb") as packed:
        require(read_exact(packed, 8) == b"CV3BP001", "native packed checkpoint version differs")
        require(read_exact(packed, 32).hex() == pointer["sha256"]
                and int.from_bytes(read_exact(packed, 8), "little") == expected_bytes,
                "native packed original identity differs")
        basis = read_basis(packed, closure)
        require(expected_basis is None or basis == expected_basis,
                "packed catalog basis identity differs")
        basis_relative = "/".join(p for p in (checkpoint_root, basis["path"]) if p)
        require(basis_relative.startswith(owned) and basis_relative != relative,
                "packed basis outside declared owner or self reference")
        # A physical basis must exist directly. Packed-to-packed chains are never followed.
        basis_path = closure.add(basis_relative, "b", expected=basis, maximum=maximum, artifact=True)
        with basis_path.open("rb") as source:
            require(read_exact(source, 8) == b"CV3CP001", "packed basis must be direct standalone")
            total = ranges = 0
            prefix = bytearray()
            while True:
                tag = read_exact(packed, 1)[0]
                if tag == 0:
                    require(not packed.read(1) and total == expected_bytes,
                            "packed checkpoint end/expanded length differs")
                    break
                ranges += 1
                require(ranges <= 131072, "packed checkpoint range limit")
                require(tag in (1, 2), "packed checkpoint unknown range")
                offset = int.from_bytes(read_exact(packed, 8), "little") if tag == 2 else None
                length = int.from_bytes(read_exact(packed, 8), "little")
                require(0 < length <= expected_bytes - total, "packed expanded length limit")
                if tag == 2:
                    require(offset + length <= basis["bytes"], "packed range outside basis")
                    source.seek(offset)
                reader = source if tag == 2 else packed
                total += length
                while length:
                    chunk = read_exact(reader, min(length, 65536))
                    prefix.extend(chunk[:max(0, 8 - len(prefix))])
                    hasher.update(chunk)
                    length -= len(chunk)
            require(bytes(prefix) == b"CV3CP001", "packed original must be standalone")
    require(hasher.hexdigest() == pointer["sha256"], "packed original byte SHA differs")
