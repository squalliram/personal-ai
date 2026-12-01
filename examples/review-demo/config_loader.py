import yaml


def load_config(text: str) -> dict:
    return yaml.load(text, Loader=yaml.Loader)
