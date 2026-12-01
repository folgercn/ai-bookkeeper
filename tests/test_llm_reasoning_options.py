import json
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.services.instruction_parser as instruction_parser_module
import app.services.llm_parser as llm_parser_module
from app.config import Settings
from app.services.instruction_parser import InstructionParser
from app.services.llm_parser import LLMParser, build_reasoning_options


def test_default_openrouter_model_is_gemini_4_hydrogen(monkeypatch):
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    default_settings = Settings(_env_file=None)
    assert default_settings.OPENROUTER_MODEL == "google/gemini-4-hydrogen"


def test_build_reasoning_options_gemini_4_family():
    for model_name in [
        "google/gemini-4-hydrogen",
        "google/gemini-4-hydrogen:nitro",
        "google/gemini-4-hydrogen:batch",
        "google/gemini-4-carbon",
        "google/gemini-4-neon",
        "google/gemini-4-argon",
        "~google/gemini-hydrogen-latest",
        "GOOGLE/GEMINI-4-HYDROGEN",
    ]:
        assert build_reasoning_options(model_name) == {"reasoning": {"effort": "medium"}}


def test_build_reasoning_options_legacy_gemini_and_other_models():
    assert build_reasoning_options("google/gemini-3.8-flash") == {"reasoning": {"effort": "minimal"}}
    assert build_reasoning_options("google/gemini-2.5-flash") == {"reasoning": {"max_tokens": 0}}
    assert build_reasoning_options("google/gemini-2.5-pro") == {}
    assert build_reasoning_options("openai/gpt-4o") == {}
    assert build_reasoning_options("") == {}
    assert build_reasoning_options(None) == {}


@pytest.mark.asyncio
async def test_llm_parser_sends_gemini_4_reasoning_payload(monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "date": "2026-12-01",
                                            "amount": 32.0,
                                            "main_category": "餐饮",
                                            "sub_category": "堂食",
                                            "payee": None,
                                            "remark": "拉面",
                                            "consumer": "全家",
                                            "is_essential": 1,
                                            "linked_asset": None,
                                            "confidence": 0.95,
                                        }
                                    ]
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

    async def fake_post(url, json=None):
        captured["url"] = url
        captured["json"] = json
        return FakeResponse()

    fake_client = MagicMock()
    fake_client.post = AsyncMock(side_effect=fake_post)

    monkeypatch.setattr(llm_parser_module.settings, "OPENROUTER_MODEL", "google/gemini-4-hydrogen")
    monkeypatch.setattr(llm_parser_module.settings, "OPENROUTER_API_KEY", "sk-or-v1-test-key")
    monkeypatch.setattr(llm_parser_module, "get_shared_http_client", lambda: fake_client)
    monkeypatch.setattr(llm_parser_module, "log_llm_conversation", AsyncMock())

    parser = LLMParser()
    items = await parser.parse("中午吃拉面32元", user_id="u1")

    assert len(items) == 1
    assert captured["url"] == "/chat/completions"
    assert captured["json"]["model"] == "google/gemini-4-hydrogen"
    assert captured["json"]["reasoning"] == {"effort": "medium"}


@pytest.mark.asyncio
async def test_instruction_parser_sends_gemini_4_reasoning_payload(monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "actions": [
                                        {
                                            "type": "modify",
                                            "targets": [1],
                                            "modifications": {"amount": 50.0},
                                        }
                                    ]
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

    async def fake_post(url, json=None):
        captured["url"] = url
        captured["json"] = json
        return FakeResponse()

    fake_client = MagicMock()
    fake_client.post = AsyncMock(side_effect=fake_post)

    monkeypatch.setattr(llm_parser_module.settings, "OPENROUTER_MODEL", "google/gemini-4-hydrogen")
    monkeypatch.setattr(llm_parser_module.settings, "OPENROUTER_API_KEY", "sk-or-v1-test-key")
    monkeypatch.setattr(instruction_parser_module.settings, "OPENROUTER_MODEL", "google/gemini-4-hydrogen")
    monkeypatch.setattr(llm_parser_module, "get_shared_http_client", lambda: fake_client)
    monkeypatch.setattr(instruction_parser_module, "log_llm_conversation", AsyncMock())

    parser = LLMParser()
    inst_parser = InstructionParser(parser)
    actions = await inst_parser.parse_instruction(
        "第1笔金额改成50",
        {
            "user_id": "u1",
            "batch_id": "b1",
            "categories": [],
            "items": [{"temp_id": 1, "status": "pending", "amount": 32.0, "remark": "拉面"}],
        },
    )

    assert actions == [{"type": "modify", "targets": [1], "modifications": {"amount": 50.0}}]
    assert captured["url"] == "/chat/completions"
    assert captured["json"]["model"] == "google/gemini-4-hydrogen"
    assert captured["json"]["reasoning"] == {"effort": "medium"}
