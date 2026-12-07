"""Fast offline unit tests for config loading, Bedrock RAG service, UI dispatch, and judge parsing.

Run offline (no AWS credentials or network calls required):
    pytest -m "not integration" -v
"""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from botocore.exceptions import BotoCoreError, ClientError
import pytest

from app.config import (
    DEFAULT_APP_HOST,
    DEFAULT_APP_PORT,
    DEFAULT_JUDGE_MODEL_ID,
    DEFAULT_MODEL_ID,
    DEFAULT_NUM_RESULTS,
    DEFAULT_REGION,
    AppSettings,
    load_settings,
)
from app.rag_service import (
    SYSTEM_PROMPT,
    answer_with_citations,
    build_rag_prompts,
    build_session,
    extract_chunk_text,
    extract_source_uri,
    format_chunks_markdown,
    retrieve_chunks,
)
from app.ui import MODE_ANSWER, MODE_CHUNKS, run_rag_ui
from tests.eval_judge import compute_verdict, parse_judge_json


# ---------------------------------------------------------------------------
# Configuration tests (`app/config.py`)
# ---------------------------------------------------------------------------


def test_load_settings_defaults_when_env_empty() -> None:
    cfg = load_settings(load_dotenv_file=False, environ={})
    assert cfg.aws_region == DEFAULT_REGION
    assert cfg.aws_profile == ""
    assert cfg.kb_id == ""
    assert cfg.model_id == DEFAULT_MODEL_ID
    assert cfg.judge_model_id == DEFAULT_JUDGE_MODEL_ID
    assert cfg.num_results == DEFAULT_NUM_RESULTS
    assert cfg.user_id == ""
    assert cfg.app_host == DEFAULT_APP_HOST
    assert cfg.app_port == DEFAULT_APP_PORT


def test_load_settings_model_arn_overrides_model_id() -> None:
    cfg = load_settings(
        load_dotenv_file=False,
        environ={
            "BEDROCK_MODEL_ID": "amazon.nova-micro-v1:0",
            "BEDROCK_MODEL_ARN": "arn:aws:bedrock:us-east-1::foundation-model/custom-model",
        },
    )
    assert cfg.model_id == "arn:aws:bedrock:us-east-1::foundation-model/custom-model"


@pytest.mark.parametrize("bad_value", ["0", "-3", "abc", "   "])
def test_load_settings_invalid_int_falls_back_to_default(bad_value: str) -> None:
    cfg = load_settings(
        load_dotenv_file=False,
        environ={
            "BEDROCK_NUM_RESULTS": bad_value,
            "APP_PORT": bad_value,
        },
    )
    assert cfg.num_results == DEFAULT_NUM_RESULTS
    assert cfg.app_port == DEFAULT_APP_PORT


def test_load_settings_os_env_takes_precedence_over_dotenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "AWS_REGION=us-west-2\n"
        "BEDROCK_KB_ID=FROMDOTENV\n"
        "APP_HOST=127.0.0.1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("APP_HOST", "0.0.0.0")
    monkeypatch.delenv("BEDROCK_KB_ID", raising=False)

    cfg = load_settings(env_path=env_file, load_dotenv_file=True)
    assert cfg.aws_region == "us-east-1"
    assert cfg.app_host == "0.0.0.0"
    assert cfg.kb_id == "FROMDOTENV"


# ---------------------------------------------------------------------------
# Session & parsing tests (`app/rag_service.py`)
# ---------------------------------------------------------------------------


def test_build_session_uses_profile_when_set(sample_settings: AppSettings) -> None:
    cfg = AppSettings(aws_region="us-east-1", aws_profile="northstar-04-workload")
    with patch("app.rag_service.boto3.Session") as mock_session:
        build_session(cfg)
    mock_session.assert_called_once_with(
        profile_name="northstar-04-workload",
        region_name="us-east-1",
    )


def test_build_session_omits_profile_in_ecs_mode(sample_settings: AppSettings) -> None:
    with patch("app.rag_service.boto3.Session") as mock_session:
        build_session(sample_settings)
    mock_session.assert_called_once_with(region_name="us-east-1")


def test_extract_chunk_text_variants() -> None:
    assert extract_chunk_text({"content": {"text": "  hello  "}}) == "hello"
    assert extract_chunk_text({"text": "  fallback text "}) == "fallback text"
    assert extract_chunk_text({"content": {}}) == ""


def test_extract_source_uri_variants() -> None:
    assert (
        extract_source_uri({"location": {"s3Location": {"uri": "s3://b/a.md"}}}, 1)
        == "s3://b/a.md"
    )
    assert (
        extract_source_uri({"location": {"webLocation": {"url": "https://example.com"}}}, 2)
        == "https://example.com"
    )
    assert (
        extract_source_uri(
            {"location": {"confluenceLocation": {"url": "https://wiki.example.com/p"}}},
            3,
        )
        == "https://wiki.example.com/p"
    )
    assert (
        extract_source_uri(
            {"location": {"sharePointLocation": {"url": "https://sp.example.com/d"}}},
            4,
        )
        == "https://sp.example.com/d"
    )
    assert (
        extract_source_uri(
            {"metadata": {"x-amz-bedrock-kb-source-uri": "s3://meta/doc.md"}},
            5,
        )
        == "s3://meta/doc.md"
    )
    assert extract_source_uri({}, 6) == "Source #6"


# ---------------------------------------------------------------------------
# Retrieval tests (`retrieve_chunks` & `format_chunks_markdown`)
# ---------------------------------------------------------------------------


def test_retrieve_chunks_rejects_blank_query(sample_settings: AppSettings) -> None:
    mock_client = MagicMock()
    chunks, err = retrieve_chunks("   ", settings=sample_settings, agent_runtime=mock_client)
    assert chunks == []
    assert err == "Please enter a question first."
    mock_client.retrieve.assert_not_called()


def test_retrieve_chunks_rejects_missing_kb_id() -> None:
    cfg = AppSettings(kb_id="")
    mock_client = MagicMock()
    chunks, err = retrieve_chunks("PTO policy?", settings=cfg, agent_runtime=mock_client)
    assert chunks == []
    assert err is not None and "BEDROCK_KB_ID" in err
    mock_client.retrieve.assert_not_called()


def test_retrieve_chunks_uses_managed_search_and_skips_empty_chunks(
    sample_settings: AppSettings,
    sample_raw_retrieval_results: list[dict[str, Any]],
) -> None:
    cfg = AppSettings(
        aws_region=sample_settings.aws_region,
        kb_id=sample_settings.kb_id,
        user_id="user-42",
    )
    mock_client = MagicMock()
    mock_client.retrieve.return_value = {
        "retrievalResults": sample_raw_retrieval_results
    }

    chunks, err = retrieve_chunks(
        "What is the PTO carryover policy?",
        top_k=3,
        settings=cfg,
        agent_runtime=mock_client,
    )

    assert err is None
    assert len(chunks) == 2
    assert [c["index"] for c in chunks] == [1, 2]
    assert "March 31" in chunks[0]["text"]
    assert chunks[0]["source"].endswith("01_pto_and_leave.md")
    assert chunks[1]["source"].endswith("03_expenses_and_travel.md")

    mock_client.retrieve.assert_called_once_with(
        knowledgeBaseId="TESTKB1234",
        retrievalQuery={"text": "What is the PTO carryover policy?"},
        retrievalConfiguration={"managedSearchConfiguration": {"numberOfResults": 3}},
        userConfiguration={"userId": "user-42"},
    )


def test_retrieve_chunks_handles_client_error(sample_settings: AppSettings) -> None:
    mock_client = MagicMock()
    mock_client.retrieve.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "Not authorized"}},
        "Retrieve",
    )

    chunks, err = retrieve_chunks(
        "PTO policy?",
        settings=sample_settings,
        agent_runtime=mock_client,
    )
    assert chunks == []
    assert err is not None
    assert "AWS Bedrock retrieval error" in err
    assert "AccessDeniedException" in err


def test_retrieve_chunks_handles_botocore_error(sample_settings: AppSettings) -> None:
    mock_client = MagicMock()
    mock_client.retrieve.side_effect = BotoCoreError()

    chunks, err = retrieve_chunks(
        "PTO policy?",
        settings=sample_settings,
        agent_runtime=mock_client,
    )
    assert chunks == []
    assert err is not None and "AWS Bedrock retrieval error" in err


def test_format_chunks_markdown_success_and_empty(
    sample_settings: AppSettings,
    sample_raw_retrieval_results: list[dict[str, Any]],
) -> None:
    mock_client = MagicMock()
    mock_client.retrieve.return_value = {
        "retrievalResults": sample_raw_retrieval_results
    }

    md = format_chunks_markdown(
        "PTO carryover",
        top_k=2,
        settings=sample_settings,
        agent_runtime=mock_client,
    )
    assert "### Retrieved Chunks (2)" in md
    assert "`0.8742`" in md
    assert "01_pto_and_leave.md" in md

    mock_client.retrieve.return_value = {"retrievalResults": []}
    empty_md = format_chunks_markdown(
        "Unrelated topic",
        settings=sample_settings,
        agent_runtime=mock_client,
    )
    assert "No relevant chunks" in empty_md


# ---------------------------------------------------------------------------
# Prompt assembly & generation tests (`build_rag_prompts`, `answer_with_citations`)
# ---------------------------------------------------------------------------


def test_build_rag_prompts_numbers_snippets_and_sources() -> None:
    chunks = [
        {"index": 1, "text": "PTO carries over up to 5 days.", "source": "s3://b/pto.md"},
        {"index": 2, "text": "Receipts needed at $25+.", "source": "s3://b/exp.md"},
    ]
    prompt, source_map = build_rag_prompts("  PTO rules?  ", chunks)
    assert "Question:\nPTO rules?" in prompt
    assert "Snippet [1] (Source: s3://b/pto.md):\nPTO carries over up to 5 days." in prompt
    assert "Snippet [2] (Source: s3://b/exp.md):\nReceipts needed at $25+." in prompt
    assert source_map == [
        "- **[1]** `s3://b/pto.md`",
        "- **[2]** `s3://b/exp.md`",
    ]


def test_answer_with_citations_success(
    sample_settings: AppSettings,
    sample_raw_retrieval_results: list[dict[str, Any]],
) -> None:
    mock_agent = MagicMock()
    mock_agent.retrieve.return_value = {
        "retrievalResults": sample_raw_retrieval_results
    }
    mock_runtime = MagicMock()
    mock_runtime.converse.return_value = {
        "output": {
            "message": {
                "content": [
                    {
                        "text": "Up to 5 unused PTO days carry over into Q1 and expire on March 31 [1]."
                    }
                ]
            }
        }
    }

    output = answer_with_citations(
        "What is the PTO carryover policy?",
        top_k=3,
        settings=sample_settings,
        agent_runtime=mock_agent,
        bedrock_runtime=mock_runtime,
    )

    assert "### Answer" in output
    assert "March 31 [1]" in output
    assert "### Sources" in output
    assert "- **[1]**" in output

    call_kwargs = mock_runtime.converse.call_args.kwargs
    assert call_kwargs["modelId"] == "amazon.nova-micro-v1:0"
    assert call_kwargs["system"] == [{"text": SYSTEM_PROMPT}]
    assert call_kwargs["inferenceConfig"] == {"temperature": 0.2, "maxTokens": 800}


def test_answer_with_citations_no_chunks_skips_converse(
    sample_settings: AppSettings,
) -> None:
    mock_agent = MagicMock()
    mock_agent.retrieve.return_value = {"retrievalResults": []}
    mock_runtime = MagicMock()

    output = answer_with_citations(
        "Does Northstar offer pet insurance?",
        settings=sample_settings,
        agent_runtime=mock_agent,
        bedrock_runtime=mock_runtime,
    )
    assert "could not find any matching passages" in output
    mock_runtime.converse.assert_not_called()


def test_answer_with_citations_handles_converse_client_error(
    sample_settings: AppSettings,
    sample_raw_retrieval_results: list[dict[str, Any]],
) -> None:
    mock_agent = MagicMock()
    mock_agent.retrieve.return_value = {
        "retrievalResults": sample_raw_retrieval_results
    }
    mock_runtime = MagicMock()
    mock_runtime.converse.side_effect = ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": "Rate exceeded"}},
        "Converse",
    )

    output = answer_with_citations(
        "What is the PTO carryover policy?",
        settings=sample_settings,
        agent_runtime=mock_agent,
        bedrock_runtime=mock_runtime,
    )
    assert "AWS Bedrock generation error" in output
    assert "ThrottlingException" in output


# ---------------------------------------------------------------------------
# UI dispatch & Judge JSON parsing tests
# ---------------------------------------------------------------------------


def test_run_rag_ui_routes_modes(sample_settings: AppSettings) -> None:
    with patch("app.ui.format_chunks_markdown", return_value="CHUNKS_OUT") as m_chunks:
        res = run_rag_ui("PTO?", MODE_CHUNKS, 4, settings=sample_settings)
    assert res == "CHUNKS_OUT"
    m_chunks.assert_called_once_with("PTO?", top_k=4, settings=sample_settings)

    with patch("app.ui.answer_with_citations", return_value="ANSWER_OUT") as m_ans:
        res = run_rag_ui("PTO?", MODE_ANSWER, 4, settings=sample_settings)
    assert res == "ANSWER_OUT"
    m_ans.assert_called_once_with("PTO?", top_k=4, settings=sample_settings)


def test_parse_judge_json_strips_markdown_fences() -> None:
    fenced = (
        "```json\n"
        '{"groundedness": 5, "citations_valid": true, "completeness": 5, '
        '"abstained": false, "reasoning": "Accurate."}\n'
        "```"
    )
    parsed = parse_judge_json(fenced)
    assert parsed["groundedness"] == 5
    assert parsed["citations_valid"] is True
    assert parsed["abstained"] is False


def test_compute_verdict_enforces_deterministic_abstention_and_pass() -> None:
    covered_ok = compute_verdict(
        {"groundedness": 5, "completeness": 5, "citations_valid": True, "abstained": False},
        should_abstain=False,
    )
    assert covered_ok["abstention_ok"] is True
    assert covered_ok["pass"] is True

    oos_ok = compute_verdict(
        {"groundedness": 5, "completeness": 5, "citations_valid": True, "abstained": True},
        should_abstain=True,
    )
    assert oos_ok["abstention_ok"] is True
    assert oos_ok["pass"] is True

    oos_hallucinated = compute_verdict(
        {"groundedness": 5, "completeness": 5, "citations_valid": True, "abstained": False},
        should_abstain=True,
    )
    assert oos_hallucinated["abstention_ok"] is False
    assert oos_hallucinated["pass"] is False
