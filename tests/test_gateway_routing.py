from copy import deepcopy
import unittest

from codex_api_proxy.gateway.config import GatewayConfig
from codex_api_proxy.gateway.errors import ConfigError, GatewayError
from codex_api_proxy.gateway.routing import ModelRouter


def config_data():
    return {"gateway": {"default_provider": "local"}, "providers": {
        "local": {"adapter": "openai", "base_url": "http://localhost:9999/v1"},
        "claude": {"adapter": "anthropic", "base_url": "http://localhost:9998/v1"},
    }, "models": {"fast": {"provider": "local", "model": "org/model", "defaults": {"temperature": 0.2},
                          "drop_params": ["seed"], "overrides": {"max_tokens": 100}}}}


class RoutingTests(unittest.TestCase):
    def test_alias_policy_and_non_mutation(self):
        router = ModelRouter(GatewayConfig.from_dict(config_data()))
        payload = {"model": "fast", "temperature": 0.8, "seed": 42, "max_tokens": 2, "tools": [{"x": 1}]}
        before = deepcopy(payload)
        result = router.resolve(payload, "chat/completions")
        self.assertEqual(result.payload["model"], "org/model")
        self.assertEqual(result.payload["temperature"], 0.8)
        self.assertEqual(result.payload["max_tokens"], 100)
        self.assertNotIn("seed", result.payload)
        result.payload["tools"][0]["x"] = 5
        self.assertEqual(payload, before)

    def test_prefix_preserves_slash_in_model(self):
        router = ModelRouter(GatewayConfig.from_dict(config_data()))
        self.assertEqual(router.resolve({"model": "local/org/model"}, "chat/completions").payload["model"], "org/model")
        self.assertEqual(router.resolve({"model": "any-future-model"}, "chat/completions").provider.name, "local")
        with self.assertRaises(GatewayError) as raised:
            router.resolve({"model": "typo/model"}, "chat/completions")
        self.assertEqual(raised.exception.status, 404)

    def test_capability_and_stream_validation(self):
        router = ModelRouter(GatewayConfig.from_dict(config_data()))
        for payload, endpoint in [({"model": "claude/x"}, "embeddings"), ({"model": "fast", "stream": "false"}, "chat/completions")]:
            with self.assertRaises(GatewayError):
                router.resolve(payload, endpoint)

    def test_configuration_rejects_invalid_routes_and_policies(self):
        for change in [
            lambda d: d["models"]["fast"].update(provider="missing"),
            lambda d: d["models"]["fast"].update(overrides={"model": "secret"}),
            lambda d: d["models"]["fast"].update(drop_params=["stream"]),
            lambda d: d["providers"]["local"].update(base_url="http://user:secret@host/v1"),
            lambda d: d["providers"]["local"].update(endpoints=["../secret"]),
            lambda d: d["providers"]["local"].update(typo="oops"),
            lambda d: d["server"].update(port=True),
        ]:
            data = config_data()
            data["server"] = {}
            change(data)
            with self.assertRaises(ConfigError):
                GatewayConfig.from_dict(data)

    def test_model_endpoint_restriction(self):
        data = config_data()
        data["models"]["fast"]["endpoints"] = ["embeddings"]
        router = ModelRouter(GatewayConfig.from_dict(data))
        with self.assertRaises(GatewayError):
            router.resolve({"model": "fast"}, "chat/completions")
        self.assertEqual(router.catalog()["data"][0]["endpoints"], ["embeddings"])

    def test_example_loads(self):
        self.assertIn("codex", GatewayConfig.load("gateway.example.toml").providers)
