from unittest.mock import MagicMock, patch

from src.harness.decision.classifier_llm import classify_failure_hybrid
from src.harness.decision.system1 import (
    CalibratedLocalBackend,
    LayaDecisionBackend,
    System1DecisionEngine,
    build_decision_engine,
)
from src.harness.model.providers.mock import MockClient
from src.harness.model.router import ModelRouter


def test_system1_choose_score_verify_and_abstention():
    engine = System1DecisionEngine(backend=CalibratedLocalBackend(), abstain_threshold=0.55)

    # Clear match decides without abstaining
    d = engine.choose(
        "pip install failed with missing dependency wheel",
        "Classify failure",
        ["dependency_error", "syntax_error", "timeout"],
    )
    assert d.abstained is False
    assert d.choice == "dependency_error"
    assert d.confidence >= 0.55

    # Ambiguous / unrelated state abstains honestly (Laya null semantics)
    amb = engine.choose("xyzzy qqqq", "Pick one", ["alpha_one", "beta_two", "gamma_three"])
    assert amb.abstained is True
    assert amb.choice is None

    # Score ranks matching files highest
    scored = engine.score("Fix bug in billing.py", "Relevant files", ["README.md", "src/billing.py", "src/auth.py"], top_k=2)
    assert scored[0].item == "src/billing.py"
    assert len(scored) == 2

    # Boolean verification flags error-laden state
    b_bad = engine.verify_bool("SyntaxError failed exception in app.py", "Is this diff clean and valid?")
    assert b_bad.answer is False

    stats = engine.stats()
    assert stats["decisions"] == 4
    assert stats["abstentions"] == 1


def test_laya_http_backend_and_fallback():
    backend = LayaDecisionBackend(endpoint="http://localhost:9999")
    assert backend.is_available() is True

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"probabilities": {"timeout": 0.92, "syntax_error": 0.08}}
    with patch("requests.post", return_value=mock_resp):
        probs = backend.choose("timed out", "kind?", ["timeout", "syntax_error"])
    assert probs["timeout"] == 0.92

    # When HTTP fails, falls back gracefully to CalibratedLocalBackend
    with patch("requests.post", side_effect=RuntimeError("offline")):
        probs_fb = backend.choose("timeout happened", "kind?", ["timeout", "syntax_error"])
    assert "timeout" in probs_fb

    assert build_decision_engine("laya").backend.name == "laya"


def test_classify_failure_hybrid_uses_system1_before_system2():
    system1 = System1DecisionEngine(backend=CalibratedLocalBackend(), abstain_threshold=0.5)
    local_llm = MagicMock()
    router = ModelRouter(primary=MockClient(), role_clients={"fast_router": local_llm})

    # Ambiguous case that Tier 1 leaves as shell_error, handled by System 1 without calling System 2 LLM
    res = classify_failure_hybrid(
        {"command": "build", "exit_code": 2, "stderr": "package conflict: file error on build artifact"},
        router=router,
        system1=system1,
    )
    assert res["category"] == "file_error"
    assert res["classified_by"].startswith("system1:")
    local_llm.generate.assert_not_called()
