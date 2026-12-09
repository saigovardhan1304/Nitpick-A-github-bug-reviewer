"""Small, closed-schema repository configuration."""

from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Literal

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode
from yaml.tokens import AliasToken, AnchorToken, TagToken

MAX_CONFIG_BYTES = 8192
Strictness = Literal["relaxed", "balanced", "strict"]


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    strictness: Strictness = "balanced"
    ignore_paths: tuple[str, ...] = ()


def load_config(text: str) -> Config:
    if len(text) > MAX_CONFIG_BYTES or len(text.encode()) > MAX_CONFIG_BYTES:
        raise ConfigError("Config exceeds 8 KiB.")
    try:
        for i, token in enumerate(yaml.scan(text)):
            if i > 256 or isinstance(token, (AliasToken, AnchorToken, TagToken)):
                raise ConfigError("Unsupported or excessively complex YAML.")
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, RecursionError):
        raise ConfigError("Invalid YAML configuration.") from None
    if root is None:
        return Config()
    if not isinstance(root, MappingNode):
        raise ConfigError("Config must be a mapping.")
    values = {}
    for key, value in root.value:
        if not isinstance(key, ScalarNode) or key.value not in {"strictness", "ignore_paths"}:
            raise ConfigError("Unknown config field.")
        if key.value in values:
            raise ConfigError("Duplicate config field.")
        if key.value == "strictness":
            if not isinstance(value, ScalarNode) or value.value not in {
                "relaxed",
                "balanced",
                "strict",
            }:
                raise ConfigError("Expected relaxed, balanced or strict.")
            values[key.value] = value.value
        else:
            if not isinstance(value, SequenceNode) or len(value.value) > 32:
                raise ConfigError("Expected a list of up to 32 path globs.")
            patterns = []
            for node in value.value:
                if (
                    not isinstance(node, ScalarNode)
                    or node.tag != "tag:yaml.org,2002:str"
                    or not 0 < len(node.value) <= 240
                    or not node.value.isprintable()
                    or "\\" in node.value
                    or any(p in {"", ".", ".."} for p in node.value.split("/"))
                ):
                    raise ConfigError("Invalid repository-relative path glob.")
                patterns.append(node.value)
            values[key.value] = tuple(patterns)
    return Config(**values)


def matches(path: str, pattern: str) -> bool:
    """Glob components match from the repo root. A whole ** matches zero or more components."""
    parts = path.split("/")
    ends = {0}
    for component in pattern.split("/"):
        if not ends:
            return False
        if component == "**":
            ends = set(range(min(ends), len(parts) + 1))
        else:
            ends = {i + 1 for i in ends if i < len(parts) and fnmatchcase(parts[i], component)}
    return len(parts) in ends
