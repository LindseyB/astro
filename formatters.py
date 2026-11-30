"""
Formatting utilities for astrology data
"""
from collections.abc import Mapping
from typing import Any

import markdown as md
import nh3


def markdown_filter(text: str | None) -> str:
    """Convert markdown text to sanitized HTML.

    The text is AI output, which a user's own input can steer, so raw HTML
    and unsafe link schemes (javascript:, data:) are stripped before the
    result is marked safe in templates.
    """
    if not text:
        return ""
    return nh3.clean(md.markdown(text, extensions=['nl2br']))


def prepare_music_genre_text(music_genre: str | None, chart_type: str = "daily") -> str:
    """
    Prepare music genre preference text for AI prompts

    Args:
        music_genre (str): The music genre preference
        chart_type (str): Either "daily" for daily horoscope or "natal" for full chart

    Returns:
        str: Formatted genre preference text for AI prompt
    """
    if not music_genre or music_genre.lower() == "any":
        return ""

    if music_genre.lower() == "other":
        if chart_type == "natal":
            return "(Please suggest a song from any genre that fits the chart)"
        else:
            return "(Please suggest songs from any genre that fits the vibe)"
    else:
        return f"(Please prioritize {music_genre} genre if possible)"


def format_planets_in_houses_for_prompt(
    planets_in_houses: Mapping[int, Mapping[str, Any]],
    house_names: Mapping[int, str],
) -> str:
    """Format house placement data for prompt consumption."""
    return "\n".join(
        f"{house_names[house_number]}: "
        + ", ".join(f"{planet['name']} in {planet['sign']}" for planet in house_data['planets'])
        for house_number, house_data in planets_in_houses.items()
    )


def format_planets_for_api(current_planets: Mapping[str, Mapping[str, Any]]) -> str:
    """
    Format planet positions for AI API consumption

    Args:
        current_planets (dict): Dictionary of planet data with sign, degree, and retrograde status

    Returns:
        str: Formatted string describing current planetary positions
    """
    planet_strings = []
    retrograde_planets = []

    for planet_name, planet_data in current_planets.items():
        # Format basic position
        position_str = f"{planet_name} in {planet_data['sign']} at {planet_data['degree']:.2f} degrees"

        # Add retrograde status
        if planet_data['retrograde']:
            position_str += " (RETROGRADE)"
            retrograde_planets.append(planet_name)
        else:
            position_str += " (direct)"

        planet_strings.append(position_str)

    # Create the complete string
    result = "CURRENT PLANETARY POSITIONS:\n"
    result += "\n".join(planet_strings)

    if retrograde_planets:
        result += f"\n\nRETROGRADE PLANETS: {', '.join(retrograde_planets)}"
    else:
        result += "\n\nNo planets are currently retrograde."

    return result
