import tomllib


def load(path="config.toml"):
    with open(path, "rb") as f:
        return tomllib.load(f)
