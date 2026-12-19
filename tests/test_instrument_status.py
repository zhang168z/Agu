import pytest

from agu.instrument_status import classify_instrument_status


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("delisted", "delisted"),
        (" DELISTED ", "delisted"),
        ("退市", "delisted"),
        ("已退市", "delisted"),
        ("inactive", "inactive"),
        ("INACTIVE", "inactive"),
        ("terminated", "inactive"),
        ("terminated_listing", "inactive"),
        ("terminated listing", "inactive"),
        ("terminated-listing", "inactive"),
        ("终止上市", "inactive"),
        ("已终止上市", "inactive"),
        ("active", None),
        ("正常", None),
        ("", None),
        (None, None),
    ],
)
def test_classify_instrument_status(status, expected):
    assert classify_instrument_status(status) == expected
