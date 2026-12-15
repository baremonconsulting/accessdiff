"""Load and validate Baremon Access Regression connection profiles."""

import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, TypedDict, cast


class Profile(TypedDict):
    account: str
    user: str
    user_type: Literal["SERVICE", "SERVICE_AGENT"]
    role: str
    warehouse: str
    database: str
    schema: str


type Profiles = dict[str, Profile]

PROFILE_FIELDS = frozenset(Profile.__annotations__)
USER_TYPES = {"SERVICE", "SERVICE_AGENT"}
ACCOUNT = re.compile(r"[A-Z0-9_]+-[A-Z0-9_]+")
CONNECTION_FIELDS = ("account", "user", "role", "warehouse", "database", "schema")


def validate_profiles(document: Mapping[str, object]) -> Profiles:
    """Validate the shape of a decoded Baremon Access Regression profile document."""
    profiles = document.get("profiles")
    if (
        document.keys() != {"profiles"}
        or not isinstance(profiles, dict)
        or not profiles
    ):
        raise ValueError("Expected a non-empty profiles table.")

    for name, profile in profiles.items():
        if not isinstance(name, str):
            raise ValueError("Profile aliases must be strings.")
        if not isinstance(profile, dict) or profile.keys() != PROFILE_FIELDS:
            raise ValueError(
                "Each profile must supply exactly the documented connection fields."
            )
        if any(
            not isinstance(value, str) or not value.strip()
            for value in profile.values()
        ):
            raise ValueError("Profile fields must contain non-empty strings.")
        if profile["user_type"] not in USER_TYPES:
            raise ValueError("Profile user_type must be SERVICE or SERVICE_AGENT.")

    return cast(Profiles, profiles)


def load_profiles(path: Path) -> Profiles:
    """Read and validate a TOML profile file."""
    with path.open("rb") as stream:
        return validate_profiles(tomllib.load(stream))


def count_profiles(path: Path) -> int:
    return len(load_profiles(path))
