"""Protocol classification tests, not mocked models or synthetic execution successes."""

import pytest
from google.genai import types

from the_lab.model import response_status


def classify(payload):
    return response_status(types.GenerateContentResponse.model_validate(payload), 1, 8192)


@pytest.mark.parametrize(
    "content",
    [
        None,
        {},
        {"parts": []},
        {"parts": [{"text": ""}]},
        {"parts": [{"text": "   "}]},
        {"parts": [{"text": "internal", "thought": True}]},
    ],
)
def test_empty_or_thought_only_content_is_never_completion(content):
    status = classify({"candidates": [{"finish_reason": "STOP", "content": content}]})
    assert not status["accepted"]
    assert status["retryable"]
    assert status["failure_kind"] == "empty_response"


def test_missing_candidate_is_retryable():
    assert classify({})["retryable"]


def test_thinking_exhaustion_is_recorded_and_partial_tool_is_not_executed():
    status = classify(
        {
            "candidates": [
                {
                    "finish_reason": "MAX_TOKENS",
                    "content": {
                        "parts": [
                            {
                                "function_call": {
                                    "name": "write_file",
                                    "args": {"path": "partial.py", "content": "x"},
                                }
                            }
                        ]
                    },
                }
            ],
            "usage_metadata": {
                "prompt_token_count": 1000,
                "thoughts_token_count": 8192,
                "candidates_token_count": 0,
            },
        }
    )
    assert not status["accepted"] and status["retryable"]
    assert status["usage"] == {"input": 1000, "output": 8192}
    assert status["thought_tokens"] == 8192
    assert status["failure_kind"] == "output_limit"


def test_diagnostic_preserves_shape_without_exposing_content_or_signatures():
    status = classify(
        {
            "candidates": [
                {
                    "finish_reason": "STOP",
                    "content": {
                        "parts": [{"text": "", "thought_signature": "c2VjcmV0LXNpZ25hdHVyZQ=="}]
                    },
                }
            ]
        }
    )
    assert status["part_fields"] == [["text", "thought_signature"]]
    assert status["failure_kind"] == "empty_response"
    assert "c2VjcmV0" not in str(status) and "secret-signature" not in str(status)


@pytest.mark.parametrize("reason", ["SAFETY", "RECITATION", "PROHIBITED_CONTENT", "SPII", "BLOCKLIST"])
def test_content_filter_is_not_retried(reason):
    status = classify({"candidates": [{"finish_reason": reason}]})
    assert not status["accepted"] and not status["retryable"]


def test_prompt_block_is_not_retried():
    assert not classify({"prompt_feedback": {"block_reason": "SAFETY"}})["retryable"]


@pytest.mark.parametrize("reason", ["MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"])
def test_provider_tool_error_is_retryable(reason):
    assert classify({"candidates": [{"finish_reason": reason}]})["retryable"]


def test_usable_tool_and_normal_answer_are_accepted_without_exposing_signatures():
    for part in [
        {"text": "Voici le résultat."},
        {"function_call": {"name": "files", "args": {"operation": "list"}}},
    ]:
        status = classify({"candidates": [{"finish_reason": "STOP", "content": {"parts": [part]}}]})
        assert status["accepted"] and not status["retryable"]
        assert "Voici le résultat." not in str(status)


def test_unknown_tool_is_not_accepted_as_success():
    status = classify(
        {
            "candidates": [
                {"content": {"parts": [{"function_call": {"name": "nonexistent", "args": {}}}]}}
            ]
        }
    )
    assert not status["accepted"] and status["retryable"]
