"""Verify unconfigured LLM raises LLMNotConfiguredError instead of returning fake error text."""

import pytest

from src.engines import deai_processor, document_composer, llm_engine


def test_is_llm_configured_false_for_empty_or_placeholder(monkeypatch):
    for bad in ("", "   ", "YOUR_DEEPSEEK_API_KEY", "your_deepseek_api_key", "PLACEHOLDER"):
        monkeypatch.setattr("src.config.user_settings.get_effective_setting", lambda k, default="", _v=bad: _v)
        assert llm_engine.is_llm_configured() is False


def test_is_llm_configured_true_for_real_key(monkeypatch):
    monkeypatch.setattr("src.config.user_settings.get_effective_setting", lambda k, default="": "sk-live-test-key-123456")
    assert llm_engine.is_llm_configured() is True


def test_call_llm_engine_raises_when_not_configured(monkeypatch):
    monkeypatch.setattr(llm_engine, "_should_use_demo_shortcut", lambda: False)
    monkeypatch.setattr("src.config.user_settings.get_effective_setting", lambda k, default="": "")
    with pytest.raises(llm_engine.LLMNotConfiguredError):
        llm_engine.call_llm_engine("hi")


def test_call_llm_engine_stream_raises_when_not_configured(monkeypatch):
    monkeypatch.setattr(llm_engine, "_should_use_demo_shortcut", lambda: False)
    monkeypatch.setattr("src.config.user_settings.get_effective_setting", lambda k, default="": "")
    with pytest.raises(llm_engine.LLMNotConfiguredError):
        list(llm_engine.call_llm_engine_stream("hi"))


def test_deai_processor_keeps_original_text_when_llm_unconfigured(monkeypatch):
    original = "这是一段用于测试的原始规划说明正文，长度超过三十个字符，不应被错误文案覆盖。"

    def _raise(*args, **kwargs):
        raise llm_engine.LLMNotConfiguredError("未配置 DEEPSEEK_API_KEY")

    monkeypatch.setattr(deai_processor, "call_llm_engine", _raise)
    assert deai_processor.deai_llm_rewrite(original) == original


def test_document_composer_returns_clean_draft_when_llm_unconfigured(monkeypatch):
    def _raise(*args, **kwargs):
        raise llm_engine.LLMNotConfiguredError("未配置 DEEPSEEK_API_KEY")

    monkeypatch.setattr(llm_engine, "call_llm_engine", _raise)
    sec = document_composer.ReportSection(
        section_id="1.1",
        title="研究背景与基地概况",
        word_count=600,
        chapter=1,
        strategy="generate",
    )
    draft = document_composer.generate_single_section(sec, ctx={})
    assert "离线演示草稿" in draft
    assert "错误：未配置" not in draft
