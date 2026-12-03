"""
People's names shown as plain 'First Last' (web/formatting.person_name).
Run: python tests/test_names.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web.formatting import person_name                       # noqa: E402


def test_officers_lose_titles_middle_names_and_suffixes():
    assert person_name("Mr. Elon R. Musk") == "Elon Musk"
    assert person_name("Dr. Lawrence Edward Page II") == "Lawrence Page"
    assert person_name("Ms. Deirdre  O'Brien") == "Deirdre O'Brien"
    assert person_name("Mr. Craig W. Safian CPA") == "Craig Safian"
    assert person_name("Mr. Brannin  McBee") == "Brannin McBee"
    print("  OK  officers: no Mr./Dr., no middle names, no Jr./CPA")


def test_sec_order_insiders_are_turned_round():
    assert person_name("COOK TIMOTHY D", sec_order=True) == "Timothy Cook"
    assert person_name("MUSK ELON REEVE", sec_order=True) == "Elon Musk"
    assert person_name("HUANG JEN-HSUN", sec_order=True) == "Jen-Hsun Huang"
    assert person_name("JONES HARVEY C JR.", sec_order=True) == "Harvey Jones"
    assert person_name("O'BRIEN DEIRDRE", sec_order=True) == "Deirdre O'Brien"
    print("  OK  Form 4 'LAST FIRST MIDDLE' becomes 'First Last'")


def test_firms_are_left_whole():
    assert person_name("MAGNETAR FINANCIAL, L.L.C.", sec_order=True) == "Magnetar Financial, L.L.C."
    assert person_name("CW OPPORTUNITY LLC", sec_order=True) == "CW Opportunity LLC"
    assert person_name("Vanguard Group Inc") == "Vanguard Group Inc"
    assert person_name(None) == "" and person_name("") == ""
    print("  OK  a firm is re-cased, never reordered or trimmed")


if __name__ == "__main__":
    failed = 0
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        print(f"{t.__name__}:")
        try:
            t()
        except AssertionError as e:
            failed += 1
            print(f"  FAIL  {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
