from nile_drift.contract import Column, Contract
from nile_drift.detect import detect
from nile_drift.profile import profile_csv

CONTRACT = Contract("t", (
    Column("id", "int", minimum=1),
    Column("amount", "int", unit="cents", typical_median=100000),
    Column("day", "date"),
    Column("tag", "text", null_rate_max=0.5),
))


def profile(tmp_path, text):
    path = tmp_path / "f.csv"
    path.write_text(text, encoding="utf-8")
    return profile_csv(path)


def kinds(tmp_path, text):
    return [(s.kind, s.column) for s in detect(CONTRACT, profile(tmp_path, text))]


def test_clean_file_has_no_signals(tmp_path):
    assert kinds(tmp_path, "id,amount,day,tag\n1,100000,2026-01-01,x\n2,120000,2026-01-02,\n") == []


def test_missing_and_extra_columns(tmp_path):
    found = kinds(tmp_path, "id,total,day,tag\n1,100000,2026-01-01,x\n")
    assert ("missing_column", "amount") in found
    assert ("extra_column", "total") in found


def test_null_code_is_a_signal_even_under_the_rate_cap(tmp_path):
    found = kinds(tmp_path, "id,amount,day,tag\n1,100000,2026-01-01,NA\n2,100000,2026-01-01,\n")
    assert ("null_codes", "tag") in found


def test_day_first_dates_are_a_signal(tmp_path):
    assert ("date_format", "day") in kinds(tmp_path, "id,amount,day,tag\n1,100000,01/02/2026,x\n")


def test_unit_shift_is_visible_only_as_a_moved_median(tmp_path):
    found = kinds(tmp_path, "id,amount,day,tag\n1,1000,2026-01-01,x\n2,1100,2026-01-01,y\n")
    assert ("distribution_shift", "amount") in found


def test_out_of_range_value_is_a_signal(tmp_path):
    assert ("range_shift", "id") in kinds(tmp_path, "id,amount,day,tag\n0,100000,2026-01-01,x\n")
