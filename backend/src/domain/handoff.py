"""Round-robin repair allocation keeps any one choir section from taking all slots."""

from collections import Counter, defaultdict, deque


def plan(records, capacity: int) -> dict:
    sections = defaultdict(deque)
    priority_order = sorted(records, key=lambda row: (
        -row["repair_priority_probability"], row["next_rehearsal_hours"], row["id"],
    ))
    for row in priority_order:
        if not row["review"]:
            sections[row["section"]].append(row)
    order = deque(sections)
    items = []
    while order and len(items) < capacity:
        section = order.popleft()
        slots = sections[section]
        items.append(slots.popleft())
        if slots:
            order.append(section)
    return {
        "capacity_unit": "music_stand_repair_slots", "items": items,
        "slots_used": len(items), "slots_free": capacity - len(items),
        "repairs_by_section": dict(sorted(Counter(r["section"] for r in items).items())),
        "awaiting_repair_ids": [r["id"] for section in order for r in sections[section]],
        "needs_second_comparison_ids": sorted(r["id"] for r in records if r["review"]),
    }
