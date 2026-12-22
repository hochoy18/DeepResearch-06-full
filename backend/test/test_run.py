"""backend/run.py 启动入口的单元测试（设计 D6）.

通过 importlib.util.spec_from_file_location 加载 backend/run.py（不启动服务器），
monkeypatch sys.modules["uvicorn"] 与 sys.modules["agent.app"]，并用记录顺序的
mock 覆盖：
  - 默认 host=127.0.0.1、port=2024、reload=False；
  - HOST/PORT 环境变量覆盖生效；
  - main() 切换 cwd 到 backend/、将 backend/src 放入 sys.path；
  - load_dotenv 调用发生在导入 agent.app 之前。
"""

import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
RUN_PY = BACKEND_DIR / "run.py"


def _load_run_module(name: str):
    """用 importlib 将 backend/run.py 加载为隔离模块（__name__ != "__main__"，不触发 main）."""
    spec = importlib.util.spec_from_file_location(name, RUN_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _RecordingAppModule(types.ModuleType):
    """伪 agent.app 模块.

    首次读取 `app` 属性（即 main() 内执行 `from agent.app import app` 的时刻）
    时记录事件与当时的 cwd，随后缓存哨兵对象，保证只记录一次。
    """

    def __init__(self, events, cwd_at_import, app_sentinel):
        """保存事件列表、cwd 记录列表与充当 app 的哨兵对象."""
        super().__init__("agent.app")
        self._events = events
        self._cwd_at_import = cwd_at_import
        self._app_sentinel = app_sentinel

    def __getattr__(self, name):
        """首次访问 app 时记录导入事件；其余属性按模块语义抛 AttributeError."""
        if name == "app":
            self._events.append("import agent.app")
            self._cwd_at_import.append(Path.cwd())
            self.__dict__["app"] = self._app_sentinel
            return self._app_sentinel
        raise AttributeError(name)


def _install_fake_modules(monkeypatch, events, cwd_at_import, app_sentinel):
    """向 sys.modules 注入伪 uvicorn / agent / agent.app，返回 fake_uvicorn."""
    fake_uvicorn = MagicMock(name="uvicorn")
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.setitem(sys.modules, "agent", types.ModuleType("agent"))
    monkeypatch.setitem(
        sys.modules, "agent.app", _RecordingAppModule(events, cwd_at_import, app_sentinel)
    )
    return fake_uvicorn


@pytest.fixture
def run_env(monkeypatch, tmp_path):
    """隔离运行环境：伪 uvicorn / agent.app + 记录式 load_dotenv + 干净 cwd 与 sys.path."""
    events: list = []
    cwd_at_import: list = []
    app_sentinel = object()

    fake_uvicorn = _install_fake_modules(monkeypatch, events, cwd_at_import, app_sentinel)

    run_module = _load_run_module("run_under_test")

    load_dotenv_mock = MagicMock(side_effect=lambda *a, **k: events.append("load_dotenv"))
    monkeypatch.setattr(run_module, "load_dotenv", load_dotenv_mock)

    # 从无关目录出发：验证 main() 自行 chdir；teardown 由 monkeypatch 恢复原 cwd
    monkeypatch.chdir(tmp_path)
    # 隔离 sys.path：移除 pytest pythonpath 预注入的 backend/src，使插入动作可观察
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != str(BACKEND_DIR / "src")])

    return SimpleNamespace(
        run_module=run_module,
        uvicorn=fake_uvicorn,
        load_dotenv=load_dotenv_mock,
        events=events,
        cwd_at_import=cwd_at_import,
        app=app_sentinel,
    )


# ═══════════════════════════════════════════════════════════════════════
# 监听地址与端口（spec：默认地址启动 / 自定义监听地址）
# ═══════════════════════════════════════════════════════════════════════


class TestListenAddress:
    """uvicorn.run 的监听参数（设计 D3）."""

    def test_default_host_port_and_reload_false(self, run_env, monkeypatch):
        """未设置 HOST/PORT 时默认监听 127.0.0.1:2024，且 reload=False."""
        monkeypatch.delenv("HOST", raising=False)
        monkeypatch.delenv("PORT", raising=False)

        run_env.run_module.main()

        run_env.uvicorn.run.assert_called_once()
        call = run_env.uvicorn.run.call_args
        assert call.args == (run_env.app,)
        assert call.kwargs["host"] == "127.0.0.1"
        assert call.kwargs["port"] == 2024
        assert call.kwargs["reload"] is False

    def test_host_port_env_override(self, run_env, monkeypatch):
        """HOST/PORT 环境变量覆盖默认监听地址，且 PORT 转为 int."""
        monkeypatch.setenv("HOST", "0.0.0.0")
        monkeypatch.setenv("PORT", "3000")

        run_env.run_module.main()

        call = run_env.uvicorn.run.call_args
        assert call.kwargs["host"] == "0.0.0.0"
        assert call.kwargs["port"] == 3000
        assert call.kwargs["reload"] is False


# ═══════════════════════════════════════════════════════════════════════
# 启动前的环境准备（spec：导入应用前加载 .env；设计 D1/D2）
# ═══════════════════════════════════════════════════════════════════════


class TestEnvironmentPrep:
    """main() 的固定准备顺序：chdir → sys.path → load_dotenv → 导入."""

    def test_chdir_to_backend_before_import_and_src_on_path(self, run_env):
        """main() 切换 cwd 到 backend/ 并把 backend/src 放入 sys.path，均先于导入 agent.app."""
        run_env.run_module.main()

        assert Path.cwd() == BACKEND_DIR
        assert sys.path[0] == str(BACKEND_DIR / "src")
        # 导入 agent.app 时刻的 cwd 已是 backend/，保证 setup_logger 的 logs/ 相对路径不偏移
        assert run_env.cwd_at_import == [BACKEND_DIR]

    def test_load_dotenv_targets_backend_env_file(self, run_env):
        """load_dotenv 以 backend/.env 为参数被调用且仅一次（override 用 dotenv 默认 False）."""
        run_env.run_module.main()

        run_env.load_dotenv.assert_called_once_with(BACKEND_DIR / ".env")

    def test_load_dotenv_happens_before_agent_app_import(self, run_env):
        """load_dotenv 调用发生在导入 agent.app 之前（记录顺序的事件列表）."""
        run_env.run_module.main()

        assert run_env.events.index("load_dotenv") < run_env.events.index("import agent.app")

    def test_runs_from_backend_dir_too(self, run_env, monkeypatch):
        """从 backend/ 目录自身执行 main() 同样正常导入并启动（spec：从 backend 目录启动）."""
        monkeypatch.chdir(BACKEND_DIR)

        run_env.run_module.main()

        run_env.uvicorn.run.assert_called_once()
        assert Path.cwd() == BACKEND_DIR


# ═══════════════════════════════════════════════════════════════════════
# 顶层导入卫生（设计 D2：模块顶层无副作用，仅 __main__ 下执行）
# ═══════════════════════════════════════════════════════════════════════


class TestModuleHygiene:
    """import run 模块本身不得产生任何启动副作用."""

    def test_import_has_no_startup_side_effects(self, monkeypatch, tmp_path):
        """顶层导入不 chdir、不加载 .env、不导入 agent.app、不调用 uvicorn.run."""
        import dotenv

        events: list = []
        load_dotenv_spy = MagicMock()
        monkeypatch.setattr(dotenv, "load_dotenv", load_dotenv_spy)
        fake_uvicorn = _install_fake_modules(monkeypatch, events, [], object())
        monkeypatch.chdir(tmp_path)

        _load_run_module("run_hygiene_check")

        fake_uvicorn.run.assert_not_called()
        load_dotenv_spy.assert_not_called()
        assert events == []
        assert Path.cwd() == tmp_path
