import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "build_visualizations", Path(__file__).resolve().parents[1] / "scripts" / "build_visualizations.py")
bv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bv)


def test_section_group():
    assert bv.section_group("s. 7 – overbreadth") == "s. 7"
    assert bv.section_group("s. 11(b)") == "s. 11"
    assert bv.section_group("s. 10(b)") == "s. 10"
    assert bv.section_group("s. 2(b)") == "s. 2(b)"
    assert bv.section_group("s. 2") == "s. 2"
    assert bv.section_group("s. 24(2)") == "s. 24(2)"
    assert bv.section_group("s. 16–22") == "s. 16–23"
    assert bv.section_group("s. 23") == "s. 16–23"
    assert bv.section_group("s. 35") is None          # not a Charter section
    assert bv.section_group("nonsense") is None


def test_case_sections_merges_sources_and_drops_vague_duplicates():
    assert bv.case_sections("s. 2(b), s. 1", "s. 2, s. 1") == ["s. 1", "s. 2(b)"]
    assert bv.case_sections("", "s. 24, s. 24(2), s. 8") == ["s. 8", "s. 24(2)"]
    assert bv.case_sections("s. 7 – abuse of process", "s. 7, s. 11") == ["s. 7", "s. 11"]
    assert bv.case_sections("", "") == []


def test_lawyer_key_ignores_punctuation_and_accents():
    assert bv.lawyer_key("Jill D. Makepeace") == bv.lawyer_key("Jill D, Makepeace")
    assert bv.lawyer_key("Amélie Pelletier-Desrosiers") == "amelie pelletier-desrosiers"
