from pydantic import SecretStr

from retroradar.config import Settings


def test_demo_mode_uses_a_separate_database(tmp_path):
    real = Settings(_env_file=None, data_dir=tmp_path)
    demo = Settings(_env_file=None, data_dir=tmp_path, demo=True)
    assert real.db_path.name == "retroradar.db"
    assert demo.db_path.name == "demo.db"
    assert real.db_path != demo.db_path


def test_missing_secrets_are_reported(tmp_path):
    problems = Settings(_env_file=None, data_dir=tmp_path).problems()
    assert any("SECRET_KEY" in p for p in problems)
    assert any("PASSWORD_HASH" in p for p in problems)


def test_complete_configuration_has_no_problems(tmp_path):
    s = Settings(
        _env_file=None,
        data_dir=tmp_path,
        secret_key=SecretStr("k" * 40),
        password_hash=SecretStr("$argon2id$v=19$m=65536,t=3,p=4$abc$def"),
    )
    assert s.problems() == []
