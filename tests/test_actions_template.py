"""GitHub Actions 无服务器部署模板校验（V0.4.1）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml

WF = Path(__file__).resolve().parent.parent / "deploy" / "github_actions" / "weekly_radar.yml"


def test_workflow_yaml_valid_and_complete():
    wf = yaml.safe_load(WF.read_text(encoding="utf-8"))
    on_block = wf.get("on", wf.get(True))  # YAML 1.1 会把裸 on 解析为布尔键 True
    assert on_block and "schedule" in on_block
    assert any("cron" in s for s in on_block["schedule"])
    job = wf["jobs"]["radar"]
    steps = job["steps"]
    run_cmds = "\n".join(s.get("run", "") for s in steps)
    for cmd in ("radar-collect", "radar-analyze", "sitegen"):
        assert f"main.py {cmd}" in run_cmds
    env = next(s["env"] for s in steps if "env" in s)
    assert env["GOI_DB_PATH"] == "data/radar.db"        # 雷达库随仓库存续
    assert "secrets.GITHUB_TOKEN" in env["GITHUB_TOKEN"]
    assert wf["permissions"]["contents"] == "write"      # 允许提交回仓库
