package decline

import (
	"testing"

	commonv1 "github.com/thew0lf/payment-orchestrator/contracts/gen/go/payorch/common/v1"
)

func TestEveryRawCodeMapsToACanonicalEntry(t *testing.T) {
	for _, d := range []Dialect{ISO8583, Reason, Numeric} {
		for raw, code := range Codes(d) {
			got := Normalize(d, raw, "")
			if got.GetCode() != code || got.GetCategory() == commonv1.DeclineCategory_DECLINE_CATEGORY_UNSPECIFIED || got.GetAdvice() == commonv1.RetryAdvice_RETRY_ADVICE_UNSPECIFIED {
				t.Errorf("%s %q: got %v", d, raw, got)
			}
			if got.GetRawCode() != raw {
				t.Errorf("%s %q: raw code not preserved", d, raw)
			}
		}
	}
}

func TestSameMeaningAcrossDialects(t *testing.T) {
	a := Normalize(ISO8583, "51", "")
	b := Normalize(Reason, "insufficient_funds", "")
	c := Normalize(Numeric, "2002", "")
	for _, x := range []*commonv1.Decline{b, c} {
		if x.GetCode() != a.GetCode() || x.GetCategory() != a.GetCategory() || x.GetAdvice() != a.GetAdvice() {
			t.Fatalf("dialects disagree: %v vs %v", a, x)
		}
	}
}

func TestUnknownCodeIsNeverCascaded(t *testing.T) {
	got := Normalize(ISO8583, "Z9", "mystery")
	if got.GetCode() != commonv1.DeclineCode_DECLINE_CODE_OTHER || got.GetAdvice() != commonv1.RetryAdvice_RETRY_ADVICE_DO_NOT_RETRY {
		t.Fatalf("unknown code: %v", got)
	}
}

func TestHardDeclinesAreNotCascaded(t *testing.T) {
	for code, e := range canonical {
		if e.category == hard && e.advice == cascade {
			t.Errorf("%v is hard but advises cascade", code)
		}
	}
}

func TestRawIsDeterministic(t *testing.T) {
	for i := 0; i < 50; i++ {
		if r := Raw(ISO8583, commonv1.DeclineCode_DECLINE_CODE_LOST_OR_STOLEN); r != "41" {
			t.Fatalf("got %q", r)
		}
	}
}

func TestEveryDialectCoversTheWholeTaxonomy(t *testing.T) {
	for _, d := range []Dialect{ISO8583, Reason, Numeric} {
		have := map[commonv1.DeclineCode]bool{}
		for _, c := range Codes(d) {
			have[c] = true
		}
		for code := range canonical {
			if code != commonv1.DeclineCode_DECLINE_CODE_OTHER && !have[code] {
				t.Errorf("%s has no raw code for %v", d, code)
			}
		}
	}
}
