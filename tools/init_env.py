import os
import secrets
from pathlib import Path


def user_tokens():
    users = ("alice", "anton", "olga", "boris")
    tokens = " ".join(f"{user}:{secrets.token_hex(24)}" for user in users)
    return f'"{tokens}"'


def init_env(root):
    env = root / ".env"
    if env.exists():
        # При обновлении сохраняем пароли БД и уже выданные ключи.
        lines = env.read_text(encoding="utf-8").splitlines()
        keys = {line.partition("=")[0].strip() for line in lines}
        missing = []
        if "NIMBUS_TOKENS" not in keys:
            missing.append(f"NIMBUS_TOKENS={user_tokens()}")
        if "NIMBUS_SERVICE_KEY" not in keys:
            missing.append(f"NIMBUS_SERVICE_KEY={secrets.token_hex(24)}")
        if missing:
            with env.open("a", encoding="utf-8") as file:
                file.write("\n" + "\n".join(missing) + "\n")
        return

    template = (root / ".env.example").read_text(encoding="utf-8")
    for key in ("POSTGRES_PASSWORD", "AGENT_DB_PASSWORD", "DOMAIN_DB_PASSWORD", "NIMBUS_SERVICE_KEY"):
        template = template.replace(f"{key}=\n", f"{key}={secrets.token_hex(24)}\n")
    template = template.replace("NIMBUS_TOKENS=\n", f"NIMBUS_TOKENS={user_tokens()}\n")
    fd = os.open(env, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(template)


if __name__ == "__main__":
    init_env(Path(__file__).resolve().parents[1])
