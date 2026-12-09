"""Handoff criterion for 合唱团谱架成对修复排程."""


RULE = {"metric": 'holdout_pair_log_loss', "operator": '<=', "threshold": 0.66,
        "success_action": 'issue_music_stand_repair_queue', "fallback_action": 'repeat_sparse_stand_comparisons'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
