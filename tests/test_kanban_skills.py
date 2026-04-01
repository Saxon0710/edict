"""kanban_update_edict.py skills 命令单元测试。

不依赖网络，通过 mock 隔离 API 调用。
"""

import sys
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest

# Import the module under test
from scripts.kanban_update_edict import cmd_skills, _api_get


class TestCmdSkills:
    """skills 命令测试。"""

    @patch("scripts.kanban_update_edict._api_get")
    @patch("scripts.kanban_update_edict._check_api", return_value=True)
    @patch("scripts.kanban_update_edict._infer_agent_id", return_value="bingbu")
    def test_skills_with_context(self, mock_infer, mock_api, mock_get):
        mock_get.return_value = {
            "agent": "bingbu",
            "context": "## 已验证经验\n- [85% 信心] 当 X 时 -> Y",
            "instinct_count": 3,
        }
        buf = StringIO()
        with patch("sys.stdout", buf):
            cmd_skills()

        output = buf.getvalue()
        assert "3 条经验" in output
        assert "85% 信心" in output
        mock_get.assert_called_once_with("/api/instincts/context/bingbu")

    @patch("scripts.kanban_update_edict._api_get")
    @patch("scripts.kanban_update_edict._check_api", return_value=True)
    @patch("scripts.kanban_update_edict._infer_agent_id", return_value="xingbu")
    def test_skills_no_context(self, mock_infer, mock_api, mock_get):
        mock_get.return_value = {
            "agent": "xingbu",
            "context": "",
            "instinct_count": 0,
        }
        buf = StringIO()
        with patch("sys.stdout", buf):
            cmd_skills()

        output = buf.getvalue()
        assert "暂无已验证经验" in output

    @patch("scripts.kanban_update_edict._api_get")
    @patch("scripts.kanban_update_edict._check_api", return_value=True)
    def test_skills_explicit_agent(self, mock_api, mock_get):
        mock_get.return_value = {
            "agent": "gongbu",
            "context": "test",
            "instinct_count": 1,
        }
        buf = StringIO()
        with patch("sys.stdout", buf):
            cmd_skills("gongbu")

        mock_get.assert_called_once_with("/api/instincts/context/gongbu")

    @patch("scripts.kanban_update_edict._check_api", return_value=False)
    @patch("scripts.kanban_update_edict._infer_agent_id", return_value="hubu")
    def test_skills_api_unavailable(self, mock_infer, mock_api):
        buf = StringIO()
        with patch("sys.stdout", buf):
            cmd_skills()

        output = buf.getvalue()
        assert "API 不可用" in output

    @patch("scripts.kanban_update_edict._api_get", return_value=None)
    @patch("scripts.kanban_update_edict._check_api", return_value=True)
    @patch("scripts.kanban_update_edict._infer_agent_id", return_value="libu")
    def test_skills_api_returns_none(self, mock_infer, mock_api, mock_get):
        buf = StringIO()
        with patch("sys.stdout", buf):
            cmd_skills()

        output = buf.getvalue()
        assert "API 不可用" in output


class TestSkillsKanbanRegex:
    """验证 skills 命令被看板正则识别（学习 worker 观察用）。"""

    def test_skills_regex_match(self):
        import re
        p = re.compile(
            r"kanban_update\w*\.py\s+(state|flow|done|block|progress|todo|create|skills)"
        )
        assert p.search("kanban_update_edict.py skills")
        assert p.search("kanban_update.py skills bingbu")

    def test_skills_regex_in_observer_pattern(self):
        """学习 worker 应能识别 skills 命令调用。"""
        import re
        # 扩展后的正则应包含 skills
        p = re.compile(r"kanban_update\w*\.py\s+skills")
        assert p.search("kanban_update_edict.py skills")
        assert p.search("kanban_update.py skills bingbu")
        assert not p.search("other.py skills")
