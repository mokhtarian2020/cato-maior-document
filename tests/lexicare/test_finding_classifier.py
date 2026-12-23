# tests/test_finding_classifier.py
"""The learned detector can only add findings and must never break an analysis."""
from cmdoc.lexicare import grounding as g

fc = g.finding_classifier          # the module object grounding actually uses (import roots differ)


def test_unavailable_detector_means_rules_only(monkeypatch):
    monkeypatch.setattr(fc, "probabilities", lambda sents: None)
    out, _ = g.ground_findings([], "Referto\nFegato steatosico.\nMilza nella norma.")
    assert out == ["Fegato steatosico."]


def test_detector_adds_but_never_hides(monkeypatch):
    monkeypatch.setattr(fc, "threshold", lambda: 0.9)
    report = "Referto\nFegato steatosico.\nDischi assottigliati con disidratazione.\nMilza nella norma."
    probs = {"Fegato steatosico.": 0.01, "Dischi assottigliati con disidratazione.": 0.97, "Milza nella norma.": 0.95}
    monkeypatch.setattr(fc, "probabilities", lambda sents: [probs[s] for s in sents])
    out, audit = g.ground_findings([], report)
    assert "Fegato steatosico." in out                          # rules keep it although the detector says no
    assert "Dischi assottigliati con disidratazione." in out    # added by the detector
    assert any(a.get("reason") == "rilevato dal classificatore" for a in audit)


def test_detector_ignores_non_findings(monkeypatch):
    monkeypatch.setattr(fc, "threshold", lambda: 0.5)
    monkeypatch.setattr(fc, "probabilities", lambda sents: [0.99] * len(sents))
    out, _ = g.ground_findings([], "Referto\nEsame ostacolato dal notevole meteorismo intestinale.")
    assert out == []
