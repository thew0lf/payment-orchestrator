import os

from assistant import secret_files


def test_files_fill_unset_variables_and_the_environment_wins(tmp_path, monkeypatch):
    d = tmp_path / "assistant-keys"
    data = d / "..2026_11_15"
    data.mkdir(parents=True)
    (d / "..data").symlink_to("..2026_11_15")  # the layout Kubernetes writes
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "PAYORCH_T_HIDDEN").write_text("x")
    monkeypatch.delenv("PAYORCH_T_HIDDEN", raising=False)

    def put(name, body):
        (data / name).write_text(body)
        (d / name).symlink_to(f"..data/{name}")

    put("PAYORCH_T_FROM_FILE", "redis://x\n")
    put("PAYORCH_T_SET", "from-file")
    put("lower", "ignored")
    monkeypatch.delenv("PAYORCH_T_FROM_FILE", raising=False)
    monkeypatch.setenv("PAYORCH_T_SET", "from-env")
    assert secret_files.load(str(tmp_path)) == 1
    assert os.environ["PAYORCH_T_FROM_FILE"] == "redis://x"
    assert os.environ["PAYORCH_T_SET"] == "from-env"
    assert "PAYORCH_T_HIDDEN" not in os.environ
    monkeypatch.delenv("PAYORCH_T_FROM_FILE")
    assert secret_files.load(str(tmp_path / "missing")) == 0
