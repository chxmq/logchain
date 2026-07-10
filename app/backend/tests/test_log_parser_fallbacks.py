

def test_assume_order_timestamp_only_when_source_lacks_one():
    from app.log_parser import _assume_order_timestamp
    errs = []
    # source line has no timestamp -> assumption applied, recorded
    item = _assume_order_timestamp(
        {"timestamp": "", "level": "ERROR", "component": "x", "message": "m"},
        "<icinga-wm> PROBLEM - Host cp2031 is DOWN", 7, errs)
    assert item["timestamp"].startswith("1970-01-01T00:00:07")
    assert any("file-order timestamp assumed" in e for e in errs)
    # source line HAS a timestamp -> strict behavior preserved
    errs2 = []
    item2 = _assume_order_timestamp(
        {"timestamp": "", "level": "ERROR", "component": "x", "message": "m"},
        "2022-01-06 12:11:53 kernel: blocked", 8, errs2)
    assert item2["timestamp"] == ""
    assert not errs2
