from hashlib import sha256
from pathlib import Path

FOLDER = Path(__file__).parents[2] / "rattle"


def test_the_stored_program_was_built_from_these_sources():
    listed = {}
    for line in (FOLDER / "built" / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split()
        listed[name] = digest
    files = [p for p in (FOLDER / "permissions").rglob("*") if p.is_file()]
    here = {str(p.relative_to(FOLDER)) for p in files} | {"built/permissions"}
    assert listed.keys() == here
    for name, digest in listed.items():
        assert sha256((FOLDER / name).read_bytes()).hexdigest() == digest, f"{name} has changed"
