"""Synthetic, temporary-only L09 fixtures; no dependency on local audit tools."""
from automation_studio import activity_ledger as ledger
from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, save_blueprint_v2


def write_wait(path):
    save_blueprint_v2(BlueprintV2Project(name="Execution latency diagnostic", entry_node="wait",
        nodes=[BlueprintV2Node("wait", "core.wait", params={"seconds": .1})]), path)


def seed_ledger(service, count=639):
    state = ledger._empty_state()
    previous = ""
    flags = {"projection_only", "business_truth_authority", "chain_of_thought_persisted",
        "strategy_memory_authority", "user_memory_authority", "runtime_plan_authority",
        "runner_authority", "input_authority", "automatic_resume_authority"}
    for n in range(1, count + 1):
        row = ledger.ActivityRecord(n, ledger.activity_record_id(f"synthetic:{n}"),
            f"synthetic:{n}", ledger.EVENT_OBSERVATION_COMMITTED, n,
            f"observation:synthetic-{n}", "", "", (), ("blueprint:sha256:" + "a" * 64,),
            "LOW_FREQUENCY", ledger.AUTHORITY_READONLY_OBSERVATION, previous, "").to_dict()
        row["record_hash"] = ledger._record_hash({k: v for k, v in row.items() if k not in flags})
        previous = row["record_hash"]
        state["records"].append(row)
    state["revision"] = count
    state["state_hash"] = ledger._state_hash(state)
    service.repository._atomic_write_unlocked(state)
