"""Rename-stable stand identity and late-record deduplication.

A formal stand renumbering only changes label strings.  The evidence that
identifies the same physical stand across releases is the travelling profile
(section and rehearsal countdown) plus, when registered, the official
old-code -> new-code mapping.  This module keeps dispatch reconciliation
independent of whichever numbering a release currently uses.
"""
from collections import OrderedDict


def profile_key(section: str, rehearsal_hours) -> str:
    """Structural profile fingerprint that travels with the stand."""
    return f"profile:{section}|{float(rehearsal_hours):g}"


def mapping_root(code: str, mappings: dict | None) -> str | None:
    """Return the original (old) code for ``code`` under an old->new map."""
    if not mappings:
        return None
    if code in mappings:
        return code
    for old, new in mappings.items():
        if code == new:
            return old
    return None


def identity_tokens(stand_id: str, section: str, rehearsal_hours, mappings: dict | None = None) -> set[str]:
    """All equivalence tokens a stand may be known by across numberings."""
    tokens = {f"code:{stand_id}", profile_key(section, rehearsal_hours)}
    root = mapping_root(stand_id, mappings)
    if root is not None:
        tokens.add(f"code:{root}")
        tokens.add(f"code:{mappings[root]}")
    return tokens


def canonical_key(stand_id: str, section: str, rehearsal_hours, mappings: dict | None = None) -> str:
    """Preferred stable key stored on every repair order.

    With a registered renumber map the original code is the canonical key
    (so old releases are read back by their original number); otherwise the
    travelling section/rehearsal profile is used.
    """
    root = mapping_root(stand_id, mappings)
    if root is not None:
        return f"code:{root}"
    return profile_key(section, rehearsal_hours)


def evidence_fingerprint(row: dict) -> tuple:
    """Content fingerprint of one comparison ticket ignoring its batch-local id."""
    return (
        row["left_stand"], row["right_stand"],
        row["left_section"], row["right_section"],
        float(row["left_rehearsal_hours"]), float(row["right_rehearsal_hours"]),
        int(row["left_first"]),
    )


def merge_late_records(existing: list[dict], late: list[dict]) -> dict:
    """Merge late-arriving tickets without duplicating stands or evidence.

    Observation ``id`` is the batch-unique ticket key.  A late ticket that
    reuses an existing id with identical content is skipped; the same id with
    different content is an error.  Exact duplicate evidence (same pair,
    profiles and vote) arriving under a new ticket id is also collapsed so a
    late resend can never list a stand twice through duplicated rows.
    """
    merged = list(existing)
    by_id = {row["id"]: row for row in merged}
    seen_evidence = {evidence_fingerprint(row) for row in merged}
    added = []
    skipped_duplicate_id = 0
    skipped_duplicate_evidence = 0
    for row in late:
        ticket_id = row["id"]
        if ticket_id in by_id:
            if evidence_fingerprint(by_id[ticket_id]) == evidence_fingerprint(row):
                skipped_duplicate_id += 1
                continue
            raise ValueError(f"Observation id {ticket_id!r} already identifies different records.")
        fingerprint = evidence_fingerprint(row)
        if fingerprint in seen_evidence:
            skipped_duplicate_evidence += 1
            continue
        seen_evidence.add(fingerprint)
        by_id[ticket_id] = row
        merged.append(row)
        added.append(ticket_id)
    # Preserve a deterministic order keyed by ticket id for downstream review.
    merged.sort(key=lambda row: row["id"])
    return {
        "rows": merged, "added_ids": added,
        "skipped_duplicate_id": skipped_duplicate_id,
        "skipped_duplicate_evidence": skipped_duplicate_evidence,
    }


def dedupe_stand_list(records: list[dict]) -> list[dict]:
    """Defensive de-duplication of a per-stand listing by stand id."""
    unique = OrderedDict()
    for record in records:
        unique.setdefault(record["id"], record)
    return list(unique.values())
