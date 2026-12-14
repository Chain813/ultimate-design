"""Unit tests for LLM engine strict online-only behavior (no built-in offline demos)."""

import pytest

from src.engines import llm_engine
from src.utils.runtime_flags import is_demo_mode


def test_offline_demo_mode_permanently_removed():
    assert is_demo_mode() is False
    assert not hasattr(llm_engine, "_DEMO_RESPONSES")
    assert not hasattr(llm_engine, "_DEFAULT_DEMO")
    assert not hasattr(llm_engine, "_select_demo_response")
    assert not hasattr(llm_engine, "_should_use_demo_shortcut")


def test_call_llm_engine_raises_without_key(monkeypatch):
    monkeypatch.setattr("src.config.user_settings.get_effective_setting", lambda k, default="": "")
    with pytest.raises(llm_engine.LLMNotConfiguredError):
        llm_engine.call_llm_engine("测试提示词", system_prompt="你是一位专业的城市规划专家。")


def test_call_llm_engine_stream_raises_without_key(monkeypatch):
    monkeypatch.setattr("src.config.user_settings.get_effective_setting", lambda k, default="": "")
    with pytest.raises(llm_engine.LLMNotConfiguredError):
        list(llm_engine.call_llm_engine_stream("测试提示词", system_prompt="你是一位专业的城市规划专家。"))


def test_is_llm_error_text_detects_empty_and_upstream_errors():
    assert llm_engine.is_llm_error_text("") is True
    assert llm_engine.is_llm_error_text("   ") is True
    assert llm_engine.is_llm_error_text("【UrbanDraw 余额不足】请先充值") is True
    assert llm_engine.is_llm_error_text("LLM 引擎异常: HTTP 502") is True
    assert llm_engine.is_llm_error_text("DeepSeek 报错: 401 - invalid key") is True
    assert llm_engine.is_llm_error_text("正常规划分析正文：控制容积率不超过 1.4。") is False
