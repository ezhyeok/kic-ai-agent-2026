import json

from diligent import iapd


class _Resp:
    def __init__(self, data):
        self._data = data
        self.fetched_at = "2026-11-10T00:00:00Z"

    def json(self):
        return self._data


class _StubClient:
    def get(self, url):
        if "/search/firm/42" in url:
            content = {
                "basicInformation": {"firmName": "EXAMPLE ADVISERS LLC", "iaScope": "ACTIVE", "advFilingDate": "6/4/2026"},
                "orgScopeStatusFlags": {"isSECRegistered": "Y"},
                "registrationStatus": [],
                "brochures": {"brochuredetails": []},
            }
            return _Resp({"hits": {"hits": [{"_source": {"iacontent": json.dumps(content)}}]}})
        hits = [
            {"_source": {"firm_source_id": "41", "firm_name": "EXAMPLE CREDIT LLC", "firm_ia_disclosure_fl": "N"}},
            {"_source": {"firm_source_id": "42", "firm_name": "EXAMPLE ADVISERS LLC", "firm_ia_disclosure_fl": "Y"}},
        ]
        return _Resp({"hits": {"hits": hits}})


def test_profile_fills_disclosure_flag_from_search_by_crd():
    p = iapd.get_firm_profile(_StubClient(), 42)
    assert p.has_disclosures is True
    assert p.sec_registered is True
