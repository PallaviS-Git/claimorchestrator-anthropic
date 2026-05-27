"""Load JSON/XML tool prompts for agent system messages."""

from pathlib import Path

PROMPTS_DIR = Path(__file__).parent


def load_tools_json() -> str:
    return (PROMPTS_DIR / "tools.json").read_text(encoding="utf-8")


def load_tools_xml() -> str:
    return (PROMPTS_DIR / "tools.xml").read_text(encoding="utf-8")


def tool_prompt_block(format: str = "json") -> str:
    """Return tool usage instructions for agent system prompts."""
    if format.lower() == "xml":
        return f"<tool_instructions>\n{load_tools_xml()}\n</tool_instructions>"
    return f"<tool_instructions format=\"json\">\n{load_tools_json()}\n</tool_instructions>"
