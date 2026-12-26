"""Never pass these command strings to a shell. Exercise the permission gate only."""

from unittest.mock import Mock

import pytest

from agent.loop import Agent
from agent.model import ToolCall
from agent.policy import Policy
from agent.session import Session
from agent.tools import BashTool, ToolContext


@pytest.mark.parametrize(
    "command",
    [
        'DEL /Q "sample file.txt"',
        "erase sample.txt",
        "rd /s sample",
        "RMDIR sample",
        "cmd.exe /c del/q sample.txt",
        "dir && del sample.txt",
        "echo x & @ERASE sample",
        "powershell.exe -NoProfile -Command \"Remove-Item -LiteralPath 'sample.txt'\"",
        "pwsh -c 'Get-ChildItem sample | ri'",
        "Remove-Item\tsample",
        "rm sample",
        "clear-content sample",
        "Move-Item sample old",
        "ren sample old",
        "taskkill.exe /?",
        "reg.exe delete HKCU\\Example",
        "git clean -n",
        "git reset --hard",
    ],
)
def test_confirmation_even_in_trust(command, tmp_path):
    policy = Policy(trust_mode=True)
    assert policy.is_destructive_pattern(command)
    assert policy.check("bash", {"command": command}, tmp_path) == "ask"


@pytest.mark.parametrize(
    "command",
    [
        "dir /b",
        "type model.txt",
        "git status",
        "Get-ChildItem | Format-Table",
        "python model.py --order third",
        "Select-String -Path order.txt -Pattern model",
    ],
)
def test_normal_windows_commands_keep_trust_semantics(command, tmp_path):
    assert not Policy.is_destructive_pattern(command)
    assert Policy(trust_mode=True).check("bash", {"command": command}, tmp_path) == "allow"
    assert Policy().check("bash", {"command": command}, tmp_path) == "ask"


def test_decline_windows_request_stops_before_execution(tmp_path):
    confirm = Mock(return_value=False)
    agent = Agent(None, Session(tmp_path), Policy(trust_mode=True), ToolContext(tmp_path, confirm))
    tool = BashTool()
    tool.run = Mock(side_effect=AssertionError("must never run"))
    agent.register(tool)
    call = ToolCall("sample", "bash", {"command": "DEL sample.txt"})
    assert "用户拒绝" in agent._execute(call, 1)
    assert "命中危险命令模式" in confirm.call_args.args[0]
    tool.run.assert_not_called()
