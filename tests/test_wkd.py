"""WKD zbase32 hash tests against published RFC 9080 vectors."""

from app.wkd_utils import wkd_hash, zbase32_encode


def test_zbase32_known_vectors() -> None:
    assert zbase32_encode(b"\x00" * 20) == "y" * 32
    assert zbase32_encode(b"\xff" * 20) == "9" * 32
    assert zbase32_encode(b"\xf8") == "9y"
    assert zbase32_encode(b"\xa8") == "iy"


def test_wkd_localpart_vectors() -> None:
    assert wkd_hash("Joe.Doe") == "iy9q119eutrkn8s1mk4r39qejnbu3n5q"
    assert wkd_hash("alice") == "kei1q4tipxxu1yj79k9kfukdhfy631xe"
    assert wkd_hash("isabell") == "mmuhurigesr7z8hzf6sh5cmfsnmiiyyr"
    assert wkd_hash("ALICE") == wkd_hash("alice")
