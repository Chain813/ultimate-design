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


def test_is_llm_configured_true_for_local_ollama_without_api_key(monkeypatch):
    def _fake_setting(k, default=""):
        if k == "LLM_API_URL":
            return "http://127.0.0.1:11434/v1/chat/completions"
        return ""

    monkeypatch.setattr("src.config.user_settings.get_effective_setting", _fake_setting)
    assert llm_engine.is_local_ollama_endpoint("http://127.0.0.1:11434/api/chat") is True
    assert llm_engine.is_local_ollama_endpoint("http://localhost:11434") is True
    assert llm_engine.is_local_ollama_endpoint("https://api.deepseek.com/chat/completions") is False
    assert llm_engine.is_llm_configured() is True


def test_call_llm_engine_local_ollama_omits_empty_auth_and_parses_native_chat(monkeypatch):
    captured: dict = {}

    class _FakeResponse:
        status_code = 200

        @staticmethod
        def json():
            return {"message": {"role": "assistant", "content": "本地 Ollama 规划分析输出"}}

    def _fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return _FakeResponse()

    def _fake_setting(k, default=""):
        if k == "LLM_API_URL":
            return "http://127.0.0.1:11434/api/chat"
        return ""

    monkeypatch.setenv("UD_LLM_MODEL", "qwen2.5:7b")
    monkeypatch.setattr(llm_engine, "_should_use_demo_shortcut", lambda: False)
    monkeypatch.setattr(llm_engine, "_augment_with_rag", lambda p, s: s)
    monkeypatch.setattr("src.config.user_settings.get_effective_setting", _fake_setting)
    monkeypatch.setattr(llm_engine.requests, "post", _fake_post)

    out = llm_engine.call_llm_engine("请分析街区肌理")
    assert out == "本地 Ollama 规划分析输出"
    assert captured["url"] == "http://127.0.0.1:11434/api/chat"
    assert "Authorization" not in captured["headers"]
    assert captured["json"]["model"] == "qwen2.5:7b"
    assert llm_engine._normalize_chat_endpoint("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1/chat/completions"
    assert llm_engine._normalize_chat_endpoint("http://127.0.0.1:11434") == "http://127.0.0.1:11434/v1/chat/completions"

