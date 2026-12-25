"""A migration recorded from a checkout with Windows line endings is the same migration."""
import hashlib

from backend.app.db import migrate as M

SQL = b"CREATE TABLE a (id int);\n-- note\n"


def test_same_file_with_either_line_ending_counts_as_unchanged(tmp_path):
    crlf = SQL.replace(b"\n", b"\r\n")
    for on_disk in (SQL, crlf):
        p = tmp_path / "0001_a.sql"
        p.write_bytes(on_disk)
        assert M._unchanged(p, hashlib.sha256(SQL).hexdigest())
        assert M._unchanged(p, hashlib.sha256(crlf).hexdigest())
        assert M._hash(p) == hashlib.sha256(SQL).hexdigest()  # new records always use LF


def test_an_edited_migration_is_still_refused(tmp_path):
    p = tmp_path / "0001_a.sql"
    p.write_bytes(b"CREATE TABLE b (id int);\n")
    assert not M._unchanged(p, hashlib.sha256(SQL).hexdigest())
