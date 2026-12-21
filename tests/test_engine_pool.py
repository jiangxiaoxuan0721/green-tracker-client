from types import SimpleNamespace

import inference.engine as engine_mod


def _fake_model(precision):
    return SimpleNamespace(
        identity={"arch": "resnet50", "precision": precision},
        loaded_at="2026-12-18T00:00:00Z",
    )


def test_two_models_can_be_loaded_and_unloaded_independently():
    engine = engine_mod.InferenceEngine()
    engine._models[("alg", "resnet50", "fp32")] = _fake_model("fp32")
    engine._models[("alg", "resnet50", "int8")] = _fake_model("int8")

    assert {m["precision"] for m in engine.loaded_models()} == {"fp32", "int8"}
    assert engine.unload_model(("alg", "resnet50", "fp32"))["unloaded"] is True
    assert len(engine.loaded_models()) == 1
    assert engine.loaded_models()[0]["key"] == ("alg", "resnet50", "int8")
    assert engine.loaded_models()[0]["model"] == "alg/resnet50/int8"
