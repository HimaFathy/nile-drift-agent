from nile_drift.profile import profile_csv


def write(tmp_path, text, name="f.csv"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_clean_header_strips_and_lowercases(tmp_path):
    path = write(tmp_path, " Order_ID ,Customer\n1,Mona Salem\n")
    profile = profile_csv(path)
    assert [c.name for c in profile.columns] == ["order_id", "customer"]


def test_null_codes_are_counted_separately_from_empty(tmp_path):
    path = write(tmp_path, "a,b\nNA,x\n,y\n1,z\n")
    column = profile_csv(path).by_name()["a"]
    assert column.coded_nulls == 1
    assert round(column.null_rate, 3) == round(2 / 3, 3)


def test_date_format_is_detected(tmp_path):
    iso = write(tmp_path, "d\n2026-01-02\n2026-03-04\n", "iso.csv")
    dmy = write(tmp_path, "d\n02/01/2026\n04/03/2026\n", "dmy.csv")
    assert profile_csv(iso).by_name()["d"].date_format == "iso"
    assert profile_csv(dmy).by_name()["d"].date_format == "dmy"


def test_median_ignores_commas_and_nulls(tmp_path):
    path = write(tmp_path, 'v\n"1,000"\n"3,000"\nNA\n"2,000"\n')
    assert profile_csv(path).by_name()["v"].median == 2000.0
