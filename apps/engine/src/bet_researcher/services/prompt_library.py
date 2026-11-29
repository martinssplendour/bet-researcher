"""Loads the versioned Gemini prompts kept in bet_researcher/prompts.

Each prompt file has a "## System instruction" section and a "## User message" section. The
user message is a string.Template: code fills its `$name` placeholders, and the values are
inserted as plain text, never interpreted.
"""

from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from string import Template

from bet_researcher.core.errors import ConfigurationError

_SYSTEM_HEADING = "## System instruction"
_USER_HEADING = "## User message"


@dataclass(frozen=True, slots=True)
class Prompt:
    """One prompt version: its system instruction and the template for the user message."""

    version: str
    system_instruction: str
    user_template: Template

    def render(self, **values: str) -> str:
        """Fill the user message. Every placeholder must be given."""
        try:
            return self.user_template.substitute(values)
        except (KeyError, ValueError) as error:
            raise ConfigurationError(
                f"Prompt {self.version} could not be filled: {error!r}."
            ) from error


@cache
def load_prompt(version: str) -> Prompt:
    """Load a prompt by version, such as "news_scout.v1"."""
    resource = files("bet_researcher.prompts").joinpath(f"{version}.md")
    try:
        text = resource.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise ConfigurationError(f"Prompt {version} does not exist.") from error
    _, has_system, rest = text.partition(_SYSTEM_HEADING)
    system, has_user, user = rest.partition(_USER_HEADING)
    if not (has_system and has_user and system.strip() and user.strip()):
        raise ConfigurationError(
            f"Prompt {version} needs '{_SYSTEM_HEADING}' and '{_USER_HEADING}' sections."
        )
    return Prompt(version, system.strip(), Template(user.strip()))
