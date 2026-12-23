from ai_orchestrator.routing.filters import Requirements
from ai_orchestrator.routing.rank import Router
from ai_orchestrator.registry.accounts import Registry
from ai_orchestrator.store.db import Database
from ai_orchestrator.config.schema import load_config


def config_text(db_path, artifact_dir, extra=""):
    return f"""
[orchestrator]
db_path = "{db_path}"
artifact_dir = "{artifact_dir}"

[limits]
max_attempts = 3
hard_ceiling = 5

[failure_policy]
cooldown_seconds = [60, 300, 1800]
jitter_max = 0.2
quota_disables_account = true

[[resources]]
id = "cheap"
type = "llm_api"
adapter = "fake"
[resources.capabilities]
domains = ["general"]
[resources.selection]
strength_tier = 1
cost_tier = "free"
[resources.privacy]
confidentiality = "suitable"

[[provider_instances]]
id = "cheap:default"
resource_id = "cheap"
[provider_instances.auth]
secret_refs = []

[[resources]]
id = "strong"
type = "llm_api"
adapter = "fake"
[resources.capabilities]
domains = ["general"]
[resources.selection]
strength_tier = 4
cost_tier = "paid"
[resources.privacy]
confidentiality = "suitable"

[[provider_instances]]
id = "strong:default"
resource_id = "strong"
[provider_instances.auth]
secret_refs = []
{extra}
"""


def make_service_config(tmp_path, extra=""):
    path = tmp_path / "config.toml"
    path.write_text(config_text(tmp_path / "db.sqlite", tmp_path / "artifacts", extra), encoding="utf-8")
    return load_config(path)


def test_smallest_capable_selected(tmp_path):
    cfg = make_service_config(tmp_path)
    db = Database(cfg.db_path)
    db.initialize()
    registry = Registry(db, cfg)
    registry.sync_declared()
    router = Router(registry, cfg)
    plan = router.plan("summarize this", Requirements.from_dict(None, "summarize this"))
    assert plan.selected_provider_instance_id == "cheap:default"
    assert plan.payload["fallback_candidates"] == ["strong:default"]
    assert plan.payload["limits"] == {"max_attempts": 3, "hard_ceiling": 5}


def test_confidential_requires_suitable_privacy(tmp_path):
    cfg = make_service_config(tmp_path)
    db = Database(cfg.db_path)
    db.initialize()
    registry = Registry(db, cfg)
    registry.sync_declared()
    with db.transaction() as conn:
        conn.execute("UPDATE resources SET privacy_json = '{\"confidentiality\":\"unknown\"}' WHERE id = 'cheap'")
    router = Router(registry, cfg)
    req = Requirements.from_dict({"confidentiality": "confidential", "domains": ["general"]}, "goal")
    plan = router.plan("goal", req)
    # cheap filtered out, strong still suitable
    assert plan.selected_provider_instance_id == "strong:default"
