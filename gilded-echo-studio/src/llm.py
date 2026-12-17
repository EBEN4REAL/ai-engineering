
import json
import os

from costs import runtime as financial
import inference
import settings
from typing import TypeVar

import ollama

from pydantic import BaseModel


T = TypeVar("T", bound=BaseModel)


class LocalLLM:

    def __init__(
        self,
        model: str | None = None,
    ):

        self.model = model or os.environ.get("GILDED_ECHO_TEXT_MODEL", "qwen3:8b")
        self.stats = dict(model_calls=0, cache_hits=0)

        self.client = ollama.Client(
            host=settings.get().ollama_host,
            timeout=600,
        )

    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
    ) -> T:

        with inference.local_slot():
            return self._generate_structured(system_prompt, user_prompt, response_model)

    def _prepare_request(self, system_prompt, user_prompt, response_model):
        from production.security import UNTRUSTED_CONTENT_POLICY
        system_prompt = system_prompt + '\n\n' + UNTRUSTED_CONTENT_POLICY
        schema = response_model.model_json_schema()
        path = inference.response_path([1, self.model, settings.get().ollama_host,
                                        system_prompt, user_prompt, schema])
        return system_prompt, schema, path

    def _cached_result(self, path, response_model):
        from compliance.registry import provider_id
        from compliance.provenance import runtime_use,cached_model_revision
        try:
            result = response_model.model_validate_json(path.read_text())
        except (OSError, ValueError):
            return None
        self.stats['cache_hits'] += 1
        financial.cache_hit(f'ollama/{self.model}','llm',{'llm_requests':1})
        runtime_use('model',self.model,provider_id=provider_id(self.model),revision=cached_model_revision(path,self.model))
        return result

    def cached_structured(self, system_prompt: str, user_prompt: str, response_model: type[T]) -> T | None:
        """Read a compatible prior response without ever initiating inference."""
        from compliance.registry import check_model
        check_model(self.model)
        _, _, path = self._prepare_request(system_prompt, user_prompt, response_model)
        return self._cached_result(path, response_model)

    def _generate_structured(self, system_prompt, user_prompt, response_model):
        from compliance.registry import check_model,provider_id
        from compliance.provenance import runtime_use,model_revision,cache_model_receipt
        check_model(self.model)
        system_prompt, schema, path = self._prepare_request(system_prompt, user_prompt, response_model)
        cached = self._cached_result(path, response_model)
        if cached is not None:
            return cached

        upper_input = len((system_prompt + user_prompt + json.dumps(schema)).encode('utf-8')) + 256
        provider = f'ollama/{self.model}'
        revision = model_revision(self.model,host=settings.get().ollama_host)
        with financial.operation(provider,'llm',{'input_tokens':upper_input,'output_tokens':4096},
                                 billing=financial.ai_billing(),
                                 metadata={'model':self.model,'input_basis':'UTF-8 bytes plus framing upper bound'}) as usage:
            self.stats['model_calls'] += 1
            response = self.client.chat(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": system_prompt,
                    },
                    {
                        "role": "user",
                        "content": (
                            user_prompt
                            + "\n\nReturn JSON matching this schema:\n"
                            + json.dumps(schema)
                        ),
                    },
                ],
                format=schema,
                think=False,
                options={
                    "temperature": 0.5,
                    "num_ctx": 8192,
                    "num_predict": 4096,
                    "repeat_penalty": 1.05,
                },
                stream=False,
                keep_alive=0,
            )

            used, basis = financial.token_usage(response,upper_input,4096)
            usage.record(used,token_basis=basis)

            content = response.message.content

            if not content:

                raise RuntimeError(
                    "Ollama returned an empty response"
                )

            result = response_model.model_validate_json(content)
            # An external tag replacement during inference leaves identity unresolved.
            revision = revision if model_revision(self.model,host=settings.get().ollama_host)==revision else None
            runtime_use('model',self.model,provider_id=provider_id(self.model),revision=revision)
            inference.atomic_json(path, result.model_dump(mode="json"))
            cache_model_receipt(path,self.model,revision)
            return result
