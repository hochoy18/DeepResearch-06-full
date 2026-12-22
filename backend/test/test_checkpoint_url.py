"""连接串归一化单测（spec: checkpoint-storage「Checkpoint 存储连接配置」）。

不依赖真实 PostgreSQL：只测纯函数与环境变量读取语义。
百分号解码由 libpq URI 解析负责，这里用 psycopg 的解析器断言其行为。
"""

import pytest

from agent.db.checkpoint_db import get_checkpoint_url, normalize_pg_url


def test_normalize_strips_asyncpg_dialect():
    """SQLAlchemy 方言前缀 +asyncpg 被剥离为标准 postgresql://。"""
    assert (
        normalize_pg_url("postgresql+asyncpg://u:p@h:5432/db")
        == "postgresql://u:p@h:5432/db"
    )


def test_normalize_strips_psycopg_dialect():
    """+psycopg / +psycopg_async 等方言前缀同样被剥离。"""
    assert (
        normalize_pg_url("postgresql+psycopg_async://u:p@h:5432/db")
        == "postgresql://u:p@h:5432/db"
    )


def test_normalize_plain_uri_unchanged():
    """无方言前缀的标准 URI 原样返回。"""
    url = "postgresql://u:p@h:5432/db"
    assert normalize_pg_url(url) == url


def test_missing_env_raises_with_var_name(monkeypatch):
    """变量缺失（或全空白）时硬失败，错误信息包含变量名。"""
    monkeypatch.delenv("DATABASE_CHECK_POINT_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_CHECK_POINT_URL"):
        get_checkpoint_url()

    monkeypatch.setenv("DATABASE_CHECK_POINT_URL", "   ")
    with pytest.raises(RuntimeError, match="DATABASE_CHECK_POINT_URL"):
        get_checkpoint_url()


def test_get_checkpoint_url_normalizes_env(monkeypatch):
    """get_checkpoint_url 读取环境变量并完成归一化。"""
    monkeypatch.setenv(
        "DATABASE_CHECK_POINT_URL",
        "postgresql+asyncpg://pgdr:pgdr%23123@127.0.0.1:5432/deepresearch_cp_v1",
    )
    assert (
        get_checkpoint_url()
        == "postgresql://pgdr:pgdr%23123@127.0.0.1:5432/deepresearch_cp_v1"
    )


def test_percent_encoded_password_decoded_by_libpq(monkeypatch):
    """归一化保留 %23 编码；psycopg（libpq）解析时解码为 #。"""
    from psycopg.conninfo import conninfo_to_dict

    monkeypatch.setenv(
        "DATABASE_CHECK_POINT_URL",
        "postgresql+asyncpg://pgdr:pgdr%23123@127.0.0.1:5432/deepresearch_cp_v1",
    )
    info = conninfo_to_dict(get_checkpoint_url())
    assert info["user"] == "pgdr"
    assert info["password"] == "pgdr#123"
    assert info["dbname"] == "deepresearch_cp_v1"
