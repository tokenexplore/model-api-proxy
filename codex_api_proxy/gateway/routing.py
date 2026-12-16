from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

from .config import GatewayConfig, ModelConfig, ProviderConfig
from .errors import GatewayError


@dataclass(frozen=True)
class ResolvedModel:
    requested_model: str
    provider: ProviderConfig
    payload: dict


class ModelRouter:
    def __init__(self, config: GatewayConfig, *, direct_models: bool = False):
        self.config = config
        self.direct_models = direct_models

    def resolve(self, payload: dict, endpoint: str) -> ResolvedModel:
        name = payload.get("model")
        if not isinstance(name, str) or not name.strip() or name != name.strip():
            raise GatewayError(400, "model must be a nonempty string", "invalid_request_error")
        policy = self.config.models.get(name)
        if policy is not None:
            provider = self.config.providers[policy.provider]
            model = policy.model
        elif "/" in name and not self.direct_models:
            prefix, model = name.split("/", 1)
            provider = self.config.providers.get(prefix)
            if provider is None or not model:
                raise GatewayError(404, "Unknown provider prefix or empty model", "model_not_found")
        elif self.config.default_provider:
            provider = self.config.providers[self.config.default_provider]
            model = name
        else:
            raise GatewayError(404, "Unknown model; use an alias or provider/model", "model_not_found")
        if endpoint not in provider.endpoints or (policy and policy.endpoints is not None and endpoint not in policy.endpoints):
            raise GatewayError(400, f"Selected model does not support endpoint {endpoint}", "unsupported_endpoint")
        stream = payload.get("stream")
        if stream is not None and not isinstance(stream, bool):
            raise GatewayError(400, "stream must be a boolean", "invalid_request_error")
        body = deepcopy(payload)
        if policy:
            for key, value in policy.defaults.items():
                body.setdefault(key, deepcopy(value))
            for key in policy.drop_params:
                body.pop(key, None)
            body.update(deepcopy(policy.overrides))
        body["model"] = model
        return ResolvedModel(name, provider, body)

    def catalog(self) -> dict:
        return {"object": "list", "data": [
            {"id": alias, "object": "model", "created": 0, "owned_by": model.provider,
             "upstream_model": model.model,
             "endpoints": list(model.endpoints if model.endpoints is not None else self.config.providers[model.provider].endpoints)}
            for alias, model in sorted(self.config.models.items())
        ]}
