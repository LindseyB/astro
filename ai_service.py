"""
AI service for astrological analysis using Anthropic Claude
"""
import os
import json
import re
from collections.abc import Iterator
from typing import Any, TypedDict, cast

from anthropic import Anthropic
from anthropic.types import TextBlockParam
from config import logger
from prompt_templates import load_prompt_template, load_prompt_text

# Client setup for Anthropic API
token = os.environ.get("ANTHROPIC_TOKEN")
model = "claude-haiku-5-5"
MAX_TOKENS = 20000
# Haiku 5.5 thinks adaptively by default; effort controls how much. Its default
# is already "medium" but we set it explicitly so the choice is visible.
DEFAULT_EFFORT = "medium"

# Initialize client as None, will be created when needed
client: Anthropic | None = None


def cached_system(system_content: str) -> list[TextBlockParam]:
    """
    Wrap a system prompt in a text block with a prompt-cache breakpoint.

    System prompts are the only part of each request that is identical across
    users, so that is where the breakpoint goes. The per-request user prompt
    (chart data, current transits, questions) stays after it, uncached.

    Note: the API silently skips caching when the prefix is shorter than the
    model's minimum cacheable length (4096 tokens for Haiku 4.5). There is no
    error, just ``cache_creation_input_tokens == 0`` in the usage logs.
    """
    return [{
        "type": "text",
        "text": system_content,
        "cache_control": {"type": "ephemeral"},
    }]


def log_cache_usage(usage: Any, label: str) -> None:
    """Log prompt-cache hit/miss token counts so cache behavior is observable."""
    if usage is None:
        return
    logger.info(
        "%s usage: input=%s cache_read=%s cache_write=%s output=%s",
        label,
        getattr(usage, "input_tokens", None),
        getattr(usage, "cache_read_input_tokens", None),
        getattr(usage, "cache_creation_input_tokens", None),
        getattr(usage, "output_tokens", None),
    )


def effort_body(effort: str) -> dict[str, Any]:
    """Request body fragment that sets thinking effort.

    The pinned SDK (anthropic 0.75.0) predates the typed ``output_config``
    argument, so it's sent through ``extra_body``. Once the SDK is upgraded this
    can become ``output_config={"effort": ...}`` directly.
    """
    return {"output_config": {"effort": effort}}


def response_text(response: Any) -> str:
    """Join the text blocks of a response.

    Haiku 5.5 can return ``thinking`` blocks before the answer, so the first
    content block isn't guaranteed to be text.
    """
    return "".join(block.text for block in response.content if block.type == "text")


class SongVerificationResult(TypedDict):
    is_real: bool
    explanation: str


def get_client() -> Anthropic:
    """Get or create Anthropic client with validation"""
    global client
    if client is None:
        if not token:
            raise ValueError("ANTHROPIC_TOKEN environment variable is not set")
        client = Anthropic(
            api_key=token,
            timeout=60.0  # 60 second timeout
        )
    return client


def call_ai_api(system_content: str, user_prompt: str) -> str | None:
    """
    Make AI API call with error handling

    Args:
        system_content (str): System prompt defining AI personality/role
        user_prompt (str): User message with chart data and request

    Returns:
        str: AI response text or None on error
    """
    try:
        logger.debug("=== AI API CALL ===")
        api_client = get_client()
        response = api_client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            extra_body=effort_body(DEFAULT_EFFORT),
            system=cached_system(system_content),
            messages=[
                {
                    "role": "user",
                    "content": user_prompt
                }
            ]
        )

        log_cache_usage(response.usage, "AI API")

        if response.stop_reason == "refusal":
            logger.warning("AI API request was declined (refusal stop reason)")
            return None

        text = response_text(response)

        # Log the response to console
        logger.debug("=== AI API RESPONSE ===")
        logger.debug(text)
        logger.debug("=== END RESPONSE ===")

        return text

    except Exception as e:
        # Handle various API errors gracefully
        error_type = type(e).__name__
        logger.error(f"AI Analysis Error ({error_type}): {str(e)}")
        return None


def stream_ai_api(system_content: str, user_prompt: str) -> Iterator[str]:
    """
    Make AI API call with streaming response

    Args:
        system_content (str): System prompt defining AI personality/role
        user_prompt (str): User message with chart data and request

    Yields:
        str: Chunks of AI response text

    Returns:
        Generator yielding response chunks or error message
    """
    try:
        logger.debug("=== STREAMING AI API CALL ===")
        # Validate token before starting stream
        api_client = get_client()
        
        with api_client.messages.stream(
            model=model,
            max_tokens=MAX_TOKENS,
            extra_body=effort_body(DEFAULT_EFFORT),
            system=cached_system(system_content),
            messages=[
                {
                    "role": "user",
                    "content": user_prompt
                }
            ]
        ) as stream:
            for text in stream.text_stream:
                yield text
            final_message = stream.get_final_message()
            log_cache_usage(final_message.usage, "Streaming AI API")
            if final_message.stop_reason == "refusal":
                logger.warning("Streaming AI API request was declined (refusal stop reason)")

    except Exception as e:
        # Handle various API errors gracefully
        error_type = type(e).__name__
        logger.error(f"AI Streaming Error ({error_type}): {str(e)}")
        # pass through error to caller for handling
        raise e


def verify_song_exists(song_info: str) -> SongVerificationResult:
    """
    Verify if a song suggestion is real using AI to double-check

    Args:
        song_info (str): Song information (title and artist)

    Returns:
        dict: {'is_real': bool, 'explanation': str}
    """
    try:
        verification_template = load_prompt_template("ai_service/song_verification_user.md")
        verification_prompt = verification_template.render(song_info=song_info)

        system_content = load_prompt_text("ai_service/song_verification_system.md")

        api_client = get_client()
        response = api_client.messages.create(
            model=model,
            # Thinking tokens count toward max_tokens, so leave headroom.
            max_tokens=int(verification_template.metadata.get('max_tokens', 2000)),
            # A yes/no lookup doesn't need much thinking.
            extra_body=effort_body("low"),
            system=cached_system(system_content),
            messages=[
                {
                    "role": "user",
                    "content": verification_prompt
                }
            ]
        )

        log_cache_usage(response.usage, "Song verification")
        result_text = response_text(response).strip()
        logger.debug(f"Verification response: {result_text}")
        
        # Extract JSON if wrapped in markdown code blocks using regex
        match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', result_text, re.DOTALL)
        if match:
            result_text = match.group(1)
        result_text = result_text.strip()
        
        result = cast(SongVerificationResult, json.loads(result_text))
        return result

    except Exception as e:
        logger.error(f"Song verification error: {str(e)}")
        # If verification fails, assume it's suspicious
        return {'is_real': False, 'explanation': 'Could not verify song existence'}
