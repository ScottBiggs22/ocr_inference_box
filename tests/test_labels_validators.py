import json
from collections import Counter

from evaluation.validators import validate, statement_from_labels

GT = json.load(open("synthetic_statements/ground_truth.json"))

# Which tamper types arithmetic/sequence validators can catch (oracle check on labels).
CATCHABLE = {"balance_break", "closing_mismatch", "inflated_salary", "date_out_of_order"}
UNCATCHABLE = {"font_substitution", "misaligned_amount", "metadata_inconsistent"}


def test_labels_match_ground_truth(labels):
    assert len(labels) == 20
    for r in GT:
        lab = labels[r["file"][:-4]]
        assert lab["pages_total"] == r["pages"] and lab["transactions"] == r["transactions"]
        assert lab["summary"]["closing"] == r["closing_balance"]
        assert lab["n_uncertain"] == 0


def test_oracle_validators_on_labels(labels):
    for doc, lab in labels.items():
        flags = validate(statement_from_labels(lab))
        t = lab["tamper"]["type"]
        if t == "none" or t in UNCATCHABLE:
            assert flags == [], (doc, flags[:3])
        else:
            assert flags, (doc, "tamper not caught", t)


def test_tamper_row_localised(labels):
    gb = labels["GB_Harrowgate_24m"]
    flags = [f for f in validate(statement_from_labels(gb)) if f.check == "running_balance"]
    assert len(flags) == 1                  # one jump, not a cascade
    # flagged row is the tampered global row (215)
    gi = gb["pages"][flags[0].page - 1]["lines"][flags[0].row]["global_index"]
    assert gi == gb["tamper"]["row"]
